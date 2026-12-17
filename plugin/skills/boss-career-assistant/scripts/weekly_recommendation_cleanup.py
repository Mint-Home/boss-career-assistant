#!/usr/bin/env python3
"""每周清理当前推荐池：先读取 BOSS“有交换”，失败关闭且保留全部历史证据。"""
from __future__ import annotations

import argparse
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable
from zoneinfo import ZoneInfo

from assistant_data import data_root, load_json, normalized, save_json
from boss_mobile import capture_ui, ensure_config, find_adb, mobile_status, run_adb
from mobile_full_discovery import bounds, resource_node, tap_node
from outreach_state import company_matches

TIMEZONE = ZoneInfo("Asia/Shanghai")
FIRST_APPLY_AT = datetime(2026, 12, 13, 12, 0, tzinfo=TIMEZONE)
STATE_NAME = "recommendation-cleanup-state.json"
REPORT_NAME = "weekly-recommendation-cleanup-report.json"
CHANNEL_PATHS = {
    "mobile_app": "recommendations.json",
    "pc_web": "pc-channel/recommendations-current.json",
}
BLOCKING_TERMS = ("安全验证", "验证码", "滑动验证", "滑块", "账号异常", "访问受限", "登录后")
BOUNDS_PATTERN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


class CleanupBlocked(RuntimeError):
    """任何无法证明安全的情况都阻止清理。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def now_iso(now: datetime | None = None) -> str:
    value = now or datetime.now().astimezone()
    return value.astimezone().isoformat(timespec="seconds")


def parse_instant(value: Any, field: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} 缺少时间")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} 时间格式无效：{text}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} 必须包含时区：{text}")
    return parsed


def next_eligible(now: datetime) -> datetime:
    local = now.astimezone(TIMEZONE)
    days = (6 - local.weekday()) % 7
    candidate = (local.replace(hour=12, minute=0, second=0, microsecond=0)
                 + __import__("datetime").timedelta(days=days))
    if candidate < local:
        candidate += __import__("datetime").timedelta(days=7)
    return max(candidate, FIRST_APPLY_AT)


def state_path(workspace: Path) -> Path:
    return data_root(workspace) / STATE_NAME


def load_cleanup_state(workspace: Path) -> dict[str, Any]:
    state = load_json(state_path(workspace), {"version": 1, "jobs": {}})
    if not isinstance(state, dict) or not isinstance(state.get("jobs"), dict):
        raise ValueError("推荐池清理状态格式无效")
    return state


def observed_after_clear(job: dict[str, Any], cleared_at: str) -> bool:
    """只有清理后再次发生真实通道观察，才允许旧岗位恢复推荐。"""
    cleared = parse_instant(cleared_at, "clearedAt")
    channels = job.get("channels") or ([job.get("channel")] if job.get("channel") else [])
    fields = []
    if "mobile_app" in channels or job.get("mobile_captured_at"):
        fields.append("mobile_captured_at")
    if "pc_web" in channels or job.get("pc_captured_at"):
        fields.append("pc_captured_at")
    for field in fields:
        value = job.get(field)
        if value and parse_instant(value, field) > cleared:
            return True
    return False


def filter_previously_cleared(
    jobs: list[dict[str, Any]], state: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    allowed: list[dict[str, Any]] = []
    suppressed: list[str] = []
    records = state.get("jobs", {})
    for job in jobs:
        if not isinstance(job, dict):
            continue
        job_id = str(job.get("job_id") or "").strip()
        record = records.get(job_id)
        if not job_id or not isinstance(record, dict):
            allowed.append(job)
            continue
        if observed_after_clear(job, record.get("clearedAt")):
            allowed.append(job)
        else:
            suppressed.append(job_id)
    return allowed, suppressed


def exchange_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        normalized(item.get("company")),
        normalized(item.get("job_title")),
        normalized(item.get("hr_name")),
    )


def merge_exchange_records(
    existing: list[dict[str, Any]], entries: list[dict[str, Any]], observed_at: str, preference: bool = False
) -> tuple[list[dict[str, Any]], int]:
    """真实 ID 优先；无 ID 时使用公司＋岗位＋HR，重复同步不会重复添加。"""
    result = [dict(item) for item in existing if isinstance(item, dict)]
    added = 0
    for raw in entries:
        item = dict(raw)
        item["interaction_type"] = "有交换"
        item["source"] = "mobile_app_chat_exchange"
        item["last_observed_at"] = observed_at
        job_id = str(item.get("job_id") or "").strip()
        found = None
        for index, old in enumerate(result):
            old_id = str(old.get("job_id") or "").strip()
            if job_id and old_id == job_id:
                found = index
                break
            if exchange_key(old) == exchange_key(item) and all(exchange_key(item)):
                found = index
                break
        if found is not None:
            merged = {**result[found], **{key: value for key, value in item.items() if value not in (None, "")}}
            result[found] = merged
            continue
        if preference:
            item.update({
                "priority": "high",
                "role_family": item.get("role_family") or "有交换岗位",
                "related_roles": item.get("related_roles") or [],
                "related_keywords": item.get("related_keywords") or [],
                "added_at": observed_at,
                "note": "来自 BOSS 手机端“有交换”实时列表；只影响本地偏好与关联岗位分析，不修改 BOSS 账号状态。",
            })
        result.append(item)
        added += 1
    return result, added


def company_equivalent(left: Any, right: Any) -> bool:
    return normalized(left) == normalized(right) or company_matches(left, right)


def retention_decision(recommendation: dict[str, Any], exchanges: list[dict[str, Any]]) -> tuple[bool, str]:
    job_id = str(recommendation.get("job_id") or "").strip()
    if job_id and any(job_id == str(item.get("job_id") or "").strip() for item in exchanges):
        return True, "exchange_job_id"
    candidates = [
        item for item in exchanges
        if normalized(item.get("job_title")) == normalized(recommendation.get("title"))
        and company_equivalent(item.get("company"), recommendation.get("company"))
    ]
    if not candidates:
        return False, "no_exchange_match"
    # 公司＋标题命中但 HR 或真实 ID 不一致时绝不误删；保守保留并留下审计原因。
    hr = normalized(recommendation.get("hr_name"))
    if hr and any(hr == normalized(item.get("hr_name")) for item in candidates):
        return True, "exchange_company_title_hr"
    return True, "exchange_identity_ambiguous_conservative_keep"


def validate_exchange_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if payload.get("filterVerified") is not True:
        raise CleanupBlocked("filter_unverified", "未能确认 BOSS“有交换”筛选已生效")
    if payload.get("startedAtTop") is not True:
        raise CleanupBlocked("list_top_unverified", "未确认从有交换列表顶部开始读取，禁止清理")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise CleanupBlocked("invalid_exchange_list", "有交换列表格式无效")
    if not entries and payload.get("emptyStateVerified") is not True:
        raise CleanupBlocked("empty_unverified", "列表为空但没有明确空状态，禁止清理")
    validated = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise CleanupBlocked("invalid_exchange_entry", "有交换条目格式无效")
        if entry.get("interaction_type") != "有交换":
            raise CleanupBlocked("wrong_interaction", "发现非“有交换”条目，禁止清理")
        if not all(str(entry.get(field) or "").strip() for field in ("company", "job_title", "hr_name")):
            raise CleanupBlocked("incomplete_exchange_entry", "有交换条目缺少公司、岗位或 HR")
        validated.append({
            "company": str(entry["company"]).strip(),
            "job_title": str(entry["job_title"]).strip(),
            "hr_name": str(entry["hr_name"]).strip(),
            "job_id": str(entry.get("job_id") or "").strip(),
            "url": str(entry.get("url") or "").strip(),
            "interaction_type": "有交换",
            "updated_at": str(entry.get("updated_at") or "").strip(),
        })
    unique: dict[tuple[str, str, str] | str, dict[str, Any]] = {}
    for entry in validated:
        key: tuple[str, str, str] | str = entry["job_id"] or exchange_key(entry)
        unique[key] = entry
    return list(unique.values())


def build_cleanup_plan(workspace: Path, entries: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    root = data_root(workspace)
    profile = load_json(root / "profile.json")
    history = load_json(root / "chat-history.json", [])
    if not isinstance(profile, dict) or not isinstance(profile.get("preferred_job_pool", []), list):
        raise ValueError("Profile 或偏好池格式无效")
    if not isinstance(history, list):
        raise ValueError("聊天历史格式无效")
    observed_at = now_iso(now)
    new_history, history_added = merge_exchange_records(history, entries, observed_at)
    new_pool, preference_added = merge_exchange_records(
        profile.get("preferred_job_pool", []), entries, observed_at, preference=True
    )
    new_profile = dict(profile)
    new_profile["preferred_job_pool"] = new_pool
    state = load_cleanup_state(workspace)
    new_state = {"version": 1, "updatedAt": observed_at, "jobs": dict(state.get("jobs", {}))}
    writes: dict[Path, Any] = {
        root / "profile.json": new_profile,
        root / "chat-history.json": new_history,
    }
    retained: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for channel, relative in CHANNEL_PATHS.items():
        path = root / relative
        if not path.exists():
            continue
        recommendations = load_json(path)
        if not isinstance(recommendations, list):
            raise ValueError(f"当前推荐快照格式无效：{path}")
        kept = []
        for recommendation in recommendations:
            if not isinstance(recommendation, dict):
                raise ValueError(f"当前推荐条目格式无效：{path}")
            keep, reason = retention_decision(recommendation, entries)
            identity = str(recommendation.get("job_id") or "").strip()
            detail = {
                "job_id": identity,
                "title": recommendation.get("title") or "",
                "company": recommendation.get("company") or "",
                "channel": channel,
                "reason": reason,
            }
            if keep:
                kept.append(recommendation)
                retained.append(detail)
                continue
            if not identity:
                raise CleanupBlocked("missing_job_id", "待移除推荐缺少真实 job_id，已停止全部清理")
            removed.append(detail)
            previous = new_state["jobs"].get(identity, {})
            new_state["jobs"][identity] = {
                **(previous if isinstance(previous, dict) else {}),
                "clearedAt": observed_at,
                "title": recommendation.get("title") or "",
                "company": recommendation.get("company") or "",
                "channels": sorted(set((previous.get("channels", []) if isinstance(previous, dict) else []) + [channel])),
                "reason": "weekly_exchange_cross_check",
            }
        writes[path] = kept
    writes[root / STATE_NAME] = new_state
    return {
        "writes": writes,
        "retained": retained,
        "removed": removed,
        "historyAdded": history_added,
        "preferenceAdded": preference_added,
    }


def write_bytes_atomic(path: Path, content: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def commit_writes(writes: dict[Path, Any]) -> None:
    """先备份全部目标；任一步失败即恢复所有文件原字节。"""
    backups = {path: path.read_bytes() if path.exists() else None for path in writes}
    try:
        for path, value in writes.items():
            save_json(path, value)
    except Exception:
        for path, original in backups.items():
            if original is None:
                path.unlink(missing_ok=True)
            else:
                write_bytes_atomic(path, original)
        raise


def filter_pixels(image: Any, node: dict[str, Any]) -> int:
    left, top, right, bottom = bounds(node)
    crop = image.crop((left, top, right, bottom)).convert("RGB")
    return sum(
        1 for red, green, blue in crop.getdata()
        if red < 110 and green > 115 and blue > 105 and green > red * 1.35 and blue > red * 1.25
    )


class MobileExchangeCollector:
    """只读取消息列表元数据；筛选状态以裁剪后的颜色证据确认，不保存聊天正文。"""

    def __init__(self, workspace: Path, max_pages: int = 30):
        self.workspace = workspace.expanduser().resolve()
        self.max_pages = max_pages
        status = mobile_status(self.workspace)
        if status.get("status") != "connected":
            raise CleanupBlocked("device_offline", f"手机未连接：{status.get('status')}")
        self.adb = find_adb(ensure_config(self.workspace))
        self.device = status.get("selectedDevice")
        if not self.adb or not self.device:
            raise CleanupBlocked("device_offline", "缺少可用的 ADB 或设备")
        self.sequence = 0
        self.captures: list[str] = []

    def capture(self, label: str) -> dict[str, Any]:
        self.sequence += 1
        page = capture_ui(self.workspace, None, None, f"weekly-exchange-{self.sequence:03d}-{label}")
        if not page.get("ok"):
            raise CleanupBlocked("blocking_ui", "页面出现登录、验证码或访问限制，已停止")
        capture_file = ensure_config(self.workspace).get("lastCaptureFile")
        if capture_file:
            self.captures.append(str(capture_file))
        return page

    def open_exchange(self) -> dict[str, Any]:
        run_adb(self.adb, self.device, ["shell", "monkey", "-p", "com.hpbr.bosszhipin", "-c", "android.intent.category.LAUNCHER", "1"])
        time.sleep(1.5)
        page = self.capture("messages-entry")
        for _ in range(4):
            if resource_node(page["nodes"], "cl_tab_3"):
                break
            run_adb(self.adb, self.device, ["shell", "input", "keyevent", "4"])
            time.sleep(0.8)
            page = self.capture("messages-back")
        message_tab = resource_node(page["nodes"], "cl_tab_3")
        if not message_tab:
            raise CleanupBlocked("messages_not_found", "无法确认 BOSS 消息页")
        tap_node(self.adb, self.device, message_tab)
        time.sleep(1.2)
        page = self.capture("messages-tab")
        target = next((node for node in page["nodes"] if node.get("text") == "有交换" and str(node.get("resourceId") or "").endswith("/tv_title")), None)
        if not target:
            raise CleanupBlocked("filter_not_found", "消息页缺少“有交换”筛选")
        tap_node(self.adb, self.device, target)
        time.sleep(1.5)
        page = self.capture("exchange-filtered")
        target = next((node for node in page["nodes"] if node.get("text") == "有交换" and str(node.get("resourceId") or "").endswith("/tv_title")), None)
        if not target or not resource_node(page["nodes"], "recyclerView"):
            raise CleanupBlocked("filter_unverified", "点击后未确认有交换筛选及消息列表")
        evidence = self.verify_filter_color(page, target)
        return {"page": page, "filterEvidence": evidence}

    def verify_filter_color(self, page: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
        try:
            from PIL import Image
        except ImportError as exc:
            raise CleanupBlocked("filter_unverified", "缺少筛选颜色核验组件") from exc
        completed = subprocess.run(
            [str(self.adb), "-s", str(self.device), "exec-out", "screencap", "-p"],
            capture_output=True, timeout=12, check=False,
        )
        if completed.returncode != 0:
            raise CleanupBlocked("filter_unverified", "无法读取筛选状态截图")
        try:
            image = Image.open(io.BytesIO(completed.stdout))
            image.load()
        except Exception as exc:
            raise CleanupBlocked("filter_unverified", "筛选状态截图无法解析") from exc
        labels = [node for node in page["nodes"] if str(node.get("resourceId") or "").endswith("/tv_title") and node.get("text") in {"全部", "新招呼", "仅沟通", "有交换"}]
        counts = {str(node["text"]): filter_pixels(image, node) for node in labels}
        target_count = counts.get("有交换", 0)
        others = [count for label, count in counts.items() if label != "有交换"]
        if target_count < 2 or (others and target_count <= max(others)):
            raise CleanupBlocked("filter_unverified", f"有交换筛选颜色状态不明确：{counts}")
        # 仅保存筛选条裁剪图，不保存会话列表或聊天正文。
        capture_file = ensure_config(self.workspace).get("lastCaptureFile")
        evidence_path = Path(capture_file).parent / "filter-state.png" if capture_file else data_root(self.workspace) / "mobile-channel" / "filter-state.png"
        left, top, right, bottom = bounds(target)
        image.crop((0, max(0, top - 46), image.width, min(image.height, bottom + 47))).save(evidence_path)
        return {"method": "selected_teal_text", "pixelCounts": counts, "evidence": str(evidence_path)}

    def entries(self, page: dict[str, Any]) -> list[dict[str, Any]]:
        nodes = page["nodes"]
        recycler = resource_node(nodes, "recyclerView")
        if not recycler:
            raise CleanupBlocked("list_not_found", "有交换消息列表缺失")
        _, list_top, _, list_bottom = bounds(recycler)
        names = sorted(
            [node for node in nodes if str(node.get("resourceId") or "").endswith("/tv_name") and str(node.get("text") or "").strip()],
            key=lambda node: bounds(node)[1],
        )
        positions = [node for node in nodes if str(node.get("resourceId") or "").endswith("/tv_position") and str(node.get("text") or "").strip()]
        dates = [node for node in nodes if str(node.get("resourceId") or "").endswith("/tv_time_v2") and str(node.get("text") or "").strip()]
        result = []
        for name in names:
            name_bounds = bounds(name)
            if name_bounds[1] < list_top or name_bounds[3] > list_bottom:
                continue
            position = min(positions, key=lambda node: abs(bounds(node)[1] - name_bounds[1]), default=None)
            date = min(dates, key=lambda node: abs(bounds(node)[1] - name_bounds[1]), default=None)
            if position is None or abs(bounds(position)[1] - name_bounds[1]) > 100 or bounds(position)[3] > list_bottom:
                continue
            company, separator, title = str(position["text"]).strip().rpartition("|")
            if not separator or not company.strip() or not title.strip():
                raise CleanupBlocked("invalid_exchange_entry", "消息职位条目缺少公司／岗位分隔")
            result.append({
                "company": company.strip(), "job_title": title.strip(), "hr_name": str(name["text"]).strip(),
                "job_id": "", "interaction_type": "有交换",
                "updated_at": str((date or {}).get("text") or "").strip(),
            })
        return result

    def return_to_top(self, page: dict[str, Any]) -> dict[str, Any]:
        """筛选可能保留上次滚动位置；先确认整页在向下回滚后不再变化。"""
        for attempt in range(self.max_pages):
            current = self.entries(page)
            if not current:
                return page  # 空列表由后续明确空状态门槛处理。
            recycler = resource_node(page["nodes"], "recyclerView")
            if not recycler:
                raise CleanupBlocked("list_not_found", "回到列表顶部前找不到滚动区域")
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            before = {exchange_key(item) for item in current}
            run_adb(self.adb, self.device, ["shell", "input", "swipe", str(x), str(top + 180), str(x), str(bottom - 180), "500"])
            time.sleep(1.0)
            page = self.capture(f"exchange-return-top-{attempt + 1}")
            after_entries = self.entries(page)
            after = {exchange_key(item) for item in after_entries}
            if before and before == after:
                return page
        raise CleanupBlocked("list_top_unverified", "多次回滚后仍无法确认有交换列表顶部")

    def collect(self) -> dict[str, Any]:
        opened = self.open_exchange()
        page = self.return_to_top(opened["page"])
        entries: dict[tuple[str, str, str], dict[str, Any]] = {}
        pages = []
        empty_verified = False
        for page_number in range(1, self.max_pages + 1):
            current = self.entries(page)
            keys = [exchange_key(item) for item in current]
            new_keys = [key for key in keys if key not in entries]
            for item in current:
                entries.setdefault(exchange_key(item), item)
            pages.append({"page": page_number, "visibleCount": len(current), "newCount": len(new_keys)})
            if page_number > 1 and keys and not new_keys:
                break
            if not current:
                visible = "\n".join(str(node.get("text") or node.get("contentDescription") or "") for node in page["nodes"])
                if page_number == 1 and any(term in visible for term in ("暂无", "没有相关", "暂无消息")):
                    empty_verified = True
                    break
                if not keys:
                    raise CleanupBlocked("empty_unverified", "有交换列表无条目且无明确结束／空状态")
            recycler = resource_node(page["nodes"], "recyclerView")
            if not recycler:
                raise CleanupBlocked("list_not_found", "无法滚动有交换消息列表")
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            run_adb(self.adb, self.device, ["shell", "input", "swipe", str(x), str(bottom - 180), str(x), str(top + 180), "500"])
            time.sleep(1.2)
            page = self.capture(f"exchange-page-{page_number + 1}")
        else:
            raise CleanupBlocked("list_not_finished", "达到滚动上限仍未确认列表结束")
        return {
            "capturedAt": now_iso(), "interactionType": "有交换", "filterVerified": True, "startedAtTop": True,
            "filterEvidence": opened["filterEvidence"], "emptyStateVerified": empty_verified,
            "pages": pages, "entries": list(entries.values()), "captures": self.captures,
            "note": "仅保存公司、HR、岗位、互动类型与页面日期；未读取或保存聊天正文。",
        }


def run_weekly_cleanup(
    workspace: Path,
    apply: bool = False,
    now: datetime | None = None,
    collector: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    workspace = workspace.expanduser().resolve()
    root = data_root(workspace)
    now = now or datetime.now().astimezone()
    local = now.astimezone(TIMEZONE)
    eligible = local >= FIRST_APPLY_AT and local.weekday() == 6 and local.hour >= 12
    report_path = root / REPORT_NAME
    base: dict[str, Any] = {
        "version": 1, "generatedAt": now_iso(local), "dryRun": not apply,
        "firstApplyAt": FIRST_APPLY_AT.isoformat(timespec="seconds"),
        "nextEligibleAt": next_eligible(local).isoformat(timespec="seconds"),
        "rule": "周日下午先读取手机 BOSS 有交换并加入偏好池；交换岗位保留，其余仅移出当前推荐快照。",
        "preserved": ["recommendation-archive.json", "outputs", "outreach-results.json", "BOSS 收藏与投递状态"],
    }
    if apply and not eligible:
        report = {**base, "ok": True, "status": "deferred", "summary": "尚未到允许清理的下周日下午；现有岗位不变。",
                  "exchangeCount": 0, "preferenceAddedCount": 0, "historyAddedCount": 0,
                  "retainedCount": 0, "removedCount": 0, "removed": [], "retained": []}
        save_json(report_path, report)
        return report
    evidence_dir = root / "mobile-channel" / "weekly-cleanup" / local.strftime("%Y%m%d-%H%M%S")
    try:
        payload = collector() if collector else MobileExchangeCollector(workspace).collect()
        entries = validate_exchange_payload(payload)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        save_json(evidence_dir / "exchange-metadata.json", payload)
        plan = build_cleanup_plan(workspace, entries, local)
        if apply:
            commit_writes(plan["writes"])
        report = {
            **base, "ok": True, "status": "completed" if apply else "preview",
            "summary": (f"已保留 {len(plan['retained'])} 条通道推荐，移出 {len(plan['removed'])} 条；偏好池新增 {plan['preferenceAdded']} 条。"
                        if apply else
                        f"预览：将保留 {len(plan['retained'])} 条通道推荐，移出 {len(plan['removed'])} 条；偏好池新增 {plan['preferenceAdded']} 条。当前岗位未改变。"),
            "exchangeCount": len(entries), "preferenceAddedCount": plan["preferenceAdded"],
            "historyAddedCount": plan["historyAdded"], "retainedCount": len(plan["retained"]),
            "removedCount": len(plan["removed"]), "retained": plan["retained"], "removed": plan["removed"],
            "evidencePath": str(evidence_dir / "exchange-metadata.json"),
            "filterEvidence": payload.get("filterEvidence"), "captures": payload.get("captures", []),
        }
    except Exception as exc:
        report = {
            **base, "ok": False, "status": "blocked",
            "errorCode": getattr(exc, "code", "cleanup_failed"), "error": str(exc),
            "summary": f"未执行推荐池清理：{exc}", "exchangeCount": 0,
            "preferenceAddedCount": 0, "historyAddedCount": 0, "retainedCount": 0,
            "removedCount": 0, "removed": [], "retained": [],
        }
    save_json(report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preview", "apply"), nargs="?", default="preview")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    report = run_weekly_cleanup(args.workspace, apply=args.command == "apply")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
