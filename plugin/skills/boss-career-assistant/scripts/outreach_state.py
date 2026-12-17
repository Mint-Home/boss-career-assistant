#!/usr/bin/env python3
"""手机沟通定位缓存与失败关闭状态规则，不执行设备写操作。"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalized(value: Any) -> str:
    return re.sub(r"[\s·•・･]+", "", str(value or "")).casefold()


def company_matches(actual: Any, expected: Any) -> bool:
    """列表别名只用于定位；完整公司主体仍在详情和分享 ID 中另行核验。"""
    left = re.sub(r"^客户公司[:：]", "", normalized(actual))
    right = re.sub(r"^客户公司[:：]", "", normalized(expected))
    if not left or not right:
        return False
    if left == right:
        return True
    for truncated, full in ((left, right), (right, left)):
        match = re.match(r"^(.*?)(?:\.{3,}|…+)$", truncated)
        if match and match.group(1) and full.startswith(match.group(1)):
            return True
    return False


def query_candidates(job: dict[str, Any], locator: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """已成功的精确查询优先；不会把本地 J 编号当作 BOSS 搜索词。"""
    locator = locator or {}
    candidates: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(query: Any, city: Any = "", list_company: Any = "") -> None:
        label = str(query or "").strip()
        key = (label, str(city or ""), str(list_company or ""))
        if label and key not in seen:
            seen.add(key)
            candidates.append({"query": label, "city": str(city or ""), "listCompany": str(list_company or "")})

    successful = locator.get("successfulSearches") or []
    for item in sorted(successful, key=lambda entry: str(entry.get("lastSucceededAt") or ""), reverse=True):
        if isinstance(item, dict):
            add(item.get("query"), item.get("city"), item.get("listCompany"))
    add(locator.get("query"), locator.get("city"), locator.get("listCompany"))
    title = str(job.get("title") or "").strip()
    add(title, str(job.get("location") or "").split("·", 1)[0], job.get("company"))
    without_code = re.sub(r"[（(][A-Za-z0-9_-]+[）)]\s*$", "", title).strip()
    add(without_code, str(job.get("location") or "").split("·", 1)[0], job.get("company"))
    return candidates


def merge_search_success(locator: dict[str, Any] | None, search: dict[str, Any]) -> dict[str, Any]:
    result = dict(locator or {})
    timestamp = now_iso()
    entry = {
        "query": str(search.get("query") or "").strip(),
        "city": str(search.get("city") or ""),
        "listCompany": str(search.get("listCompany") or ""),
        "lastSucceededAt": timestamp,
    }
    if not entry["query"]:
        raise ValueError("成功定位缓存缺少真实搜索词")
    history = [item for item in result.get("successfulSearches", []) if isinstance(item, dict)]
    identity = (entry["query"], entry["city"], entry["listCompany"])
    history = [item for item in history if (item.get("query"), item.get("city"), item.get("listCompany")) != identity]
    history.insert(0, entry)
    result.update({
        "query": entry["query"], "city": entry["city"], "listCompany": entry["listCompany"],
        "successfulSearches": history[:8], "lastSucceededAt": timestamp,
    })
    for field in ("canonicalUrl", "detailCompany", "hrName", "evidenceCapture"):
        if search.get(field):
            result[field] = search[field]
    return result


def record_search_failure(locator: dict[str, Any] | None, search: dict[str, Any]) -> dict[str, Any]:
    result = dict(locator or {})
    attempts = [item for item in result.get("recentFailures", []) if isinstance(item, dict)]
    attempts.append({
        "query": str(search.get("query") or ""), "city": str(search.get("city") or ""),
        "listCompany": str(search.get("listCompany") or ""), "failedAt": now_iso(),
        "reason": str(search.get("reason") or "未定位精确岗位"), "evidenceCapture": search.get("evidenceCapture"),
    })
    result["recentFailures"] = attempts[-12:]
    return result


SEND_KEYS = {
    "png": ("pngSent", "pngAttemptedAt"),
    "greeting": ("greetingSent", "greetingAttemptedAt"),
    "pdf": ("pdfSent", "pdfAttemptedAt"),
}


def required_send_sides(outreach: dict[str, Any] | None = None) -> tuple[str, ...]:
    """新沟通默认发送 PNG、打招呼语和 PDF；配置只能显式调整内容项。"""
    config = outreach or {}
    flags = (("png", "send_resume_png"), ("greeting", "send_greeting"), ("pdf", "send_resume_pdf"))
    return tuple(side for side, key in flags if config.get(key, True) is True)


def send_sides_complete(result: dict[str, Any], outreach: dict[str, Any] | None = None) -> bool:
    return all(result.get(SEND_KEYS[side][0]) is True for side in required_send_sides(outreach))


def assert_new_send_attempt(result: dict[str, Any], side: str) -> None:
    if side not in SEND_KEYS:
        raise ValueError("未知发送侧")
    sent_key, attempted_key = SEND_KEYS[side]
    if result.get(sent_key):
        raise RuntimeError(f"{side} 已有真实送达证据，禁止重复发送")
    if result.get(attempted_key):
        raise RuntimeError(f"{side} 曾点击发送但尚未核验送达；只允许运行 check-delivery，禁止盲目重试")


def mark_send_attempt(result: dict[str, Any], side: str) -> None:
    assert_new_send_attempt(result, side)
    result[SEND_KEYS[side][1]] = now_iso()


def plan_pdf_attachment_rotation(
    attachments: list[dict[str, Any]], new_name: str, next_slot: int = 1, max_slots: int = 3,
) -> dict[str, Any]:
    """按 BOSS 当前附件顺序规划循环槽位；删除前仍须按文件名重新定位。

    attachments 必须来自当前页面的实际顺序，不能靠历史文件名或固定坐标猜测。
    同名附件已存在时直接复用；未满时不删除；满 3 份时只返回计划，不执行删除。
    """
    if not new_name.strip().lower().endswith(".pdf"):
        raise ValueError("轮换目标必须是 PDF 文件名")
    if max_slots != 3:
        raise ValueError("BOSS 当前附件槽位上限必须为 3")
    if not 1 <= next_slot <= max_slots:
        raise ValueError("下一个轮换槽位必须为 1–3")
    names = [str(item.get("name") or item.get("fileName") or "").strip() for item in attachments]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError("附件文件名缺失或重复，禁止规划删除")
    if len(attachments) > max_slots:
        raise ValueError("当前附件数量超过页面上限，需人工核查")
    if new_name in names:
        return {"action": "use_existing", "newName": new_name, "deleteName": None,
                "slot": names.index(new_name) + 1, "nextSlot": next_slot, "maxSlots": max_slots}
    if len(attachments) < max_slots:
        return {"action": "upload_without_delete", "newName": new_name, "deleteName": None,
                "slot": len(attachments) + 1, "nextSlot": next_slot, "maxSlots": max_slots}
    target = attachments[next_slot - 1]
    return {
        "action": "replace_sequential_slot", "newName": new_name,
        "deleteName": names[next_slot - 1], "slot": next_slot,
        "nextSlot": next_slot % max_slots + 1, "maxSlots": max_slots,
        "targetUpdatedAt": target.get("updatedAt") or target.get("updated_at"),
        "requiresFreshNameVerification": True,
    }


def media_approval_ready(result: dict[str, Any]) -> bool:
    approval = result.get("mediaApproval") or {}
    required = ("albumScreenshot", "previewScreenshot", "originalScreenshot")
    return bool(approval.get("approved") and all(approval.get(field) for field in required))
