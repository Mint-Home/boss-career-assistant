#!/usr/bin/env python3
"""手机 BOSS 多轮刷新、全可见条目详情、真实分享身份与断点保存；全程只读。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

from assistant_data import discovery_plan, load_json, save_json
from boss_mobile import config_path, ensure_config, find_adb, mobile_status, run_adb
from mobile_keyword_bridge import (
    BOSS_PACKAGE,
    KeywordBridgeError,
    QuietHandler,
    copy_keyword_to_boss,
    find_node,
    snapshot,
    tap_node,
)
from mobile_run_state import update_source

URL_PATTERN = re.compile(r"https://m\.zhipin\.com/mpa/html/weijd/weijd-job/([A-Za-z0-9_-]+)")
BOUNDS_PATTERN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def planned_sources(workspace: Path, expected_tabs: list[str] | None = None) -> list[str]:
    """关键词读取最新 Profile；期望岗位只使用用户已在 App 确认的标签。"""
    config = ensure_config(workspace)
    tabs = expected_tabs if expected_tabs else config.get("expectedJobTabs") or []
    tabs = list(dict.fromkeys(str(tab).strip() for tab in tabs if str(tab).strip()))
    if not tabs:
        raise ValueError("请先在实际 App 推荐页确认全部期望岗位标签，并用 --expected-tab 逐项提供；不得从 Profile 猜测")
    if expected_tabs:
        config["expectedJobTabs"] = tabs
        save_json(config_path(workspace), config)
    sources = ["recommended_feed"] + [f"expected:{tab}" for tab in tabs]
    plan = discovery_plan(workspace)
    sources.extend(
        f"keyword:{str(item.get('query')).strip()}"
        for item in plan.get("searchQueue", [])
        if str(item.get("query") or "").strip()
    )
    return list(dict.fromkeys(sources))


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def bounds(node: dict[str, Any]) -> tuple[int, int, int, int]:
    match = BOUNDS_PATTERN.fullmatch(str(node.get("bounds") or ""))
    if not match:
        raise RuntimeError(f"节点缺少有效 bounds：{node}")
    return tuple(int(value) for value in match.groups())


def field(nodes: list[dict[str, Any]], resource_id: str) -> str:
    suffix = "/" + resource_id
    node = next((item for item in nodes if str(item.get("resourceId") or "").endswith(suffix)), None)
    return str((node or {}).get("text") or "").strip()


def resource_node(nodes: list[dict[str, Any]], resource_id: str) -> dict[str, Any] | None:
    suffix = "/" + resource_id
    return next((item for item in nodes if str(item.get("resourceId") or "").endswith(suffix)), None)


def clean_title(value: str) -> str:
    return re.sub(r"\s*(?:&@|@%|&%|@@)$", "", value.strip()).strip()


def signature(entries: list[dict[str, Any]]) -> str:
    raw = "\n".join(f"{item['listTitle']}|{item.get('listCompany', '')}" for item in entries)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def reset_round_history(source: dict[str, Any], round_number: int) -> None:
    """失败轮次重跑只替换本轮，已完成轮次和记录不得重复累计。"""
    source["records"] = [item for item in source.get("records", []) if item.get("round") != round_number]
    source["failures"] = [item for item in source.get("failures", []) if item.get("round") != round_number]


def configure_checkpoint(checkpoint: dict[str, Any], rounds: int, until_repeat: bool) -> dict[str, Any]:
    """固定轮次保持原契约；自适应模式允许从旧断点增加安全上限。"""
    if until_repeat:
        checkpoint["stopMode"] = "repeat_page"
        checkpoint["maxRounds"] = rounds
        checkpoint["rounds"] = rounds
    elif checkpoint.get("rounds") != rounds:
        raise RuntimeError("断点刷新轮数与本次参数不一致")
    return checkpoint


def analyze_repeat_round(source: dict[str, Any], round_number: int) -> dict[str, Any]:
    """仅当本轮全部真实岗位 ID 都是历史岗位时，判定本来源可停止。"""
    round_data = source.get("rounds", {}).get(str(round_number), {})
    current_ids = {item["job_id"] for item in source.get("records", []) if item.get("round") == round_number}
    previous_ids = {item["job_id"] for item in source.get("records", []) if int(item.get("round", 0)) < round_number}
    new_ids = current_ids - previous_ids
    duplicate_ids = current_ids & previous_ids
    all_repeated = round_data.get("status") == "completed" and bool(current_ids) and not new_ids
    result = {
        "newJobCount": len(new_ids),
        "duplicateJobCount": len(duplicate_ids),
        "newJobIds": sorted(new_ids),
        "duplicateJobIds": sorted(duplicate_ids),
        "allJobsRepeated": all_repeated,
    }
    round_data.update(result)
    return result


class ClipboardReader:
    def __init__(self, flow: "MobileFlow"):
        self.flow = flow
        self.directory = flow.private_root
        self.page = self.directory / "clipboard-reader.html"
        self.page.write_text("""<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>只读链接核验</title><style>body{margin:32px}input{width:95%;font-size:24px;padding:20px}</style><label for='clipboard'>岗位分享链接</label><input id='clipboard' autocomplete='off'><script>window.addEventListener('load',()=>document.getElementById('clipboard').focus());</script></html>""", encoding="utf-8")
        handler = partial(QuietHandler, directory=str(self.directory))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.counter = 0
        self.reversed = False
        run_adb(self.flow.adb, self.flow.device, ["reverse", f"tcp:{self.port}", f"tcp:{self.port}"])
        self.reversed = True

    def read(self) -> str:
        self.counter += 1
        run_adb(self.flow.adb, self.flow.device, [
            "shell", "am", "start", "-a", "android.intent.action.VIEW",
            "-d", f"http://127.0.0.1:{self.port}/clipboard-reader.html?read={self.counter}",
            "-p", self.flow.browser,
        ])
        time.sleep(2)
        page = self.flow.capture("clipboard-ready")
        node = find_node(page["nodes"], "clipboard")
        if not node:
            raise RuntimeError("剪贴板核验输入框未加载")
        tap_node(self.flow.adb, self.flow.device, node)
        run_adb(self.flow.adb, self.flow.device, ["shell", "input", "keyevent", "279"])
        time.sleep(0.8)
        pasted = self.flow.capture("clipboard-readback")
        pasted_node = find_node(pasted["nodes"], "clipboard")
        value = str((pasted_node or {}).get("text") or "").strip()
        if not value.startswith("https://"):
            raise RuntimeError(f"剪贴板不是有效岗位 HTTPS 链接：{value[:120]}")
        return value

    def close(self) -> None:
        if self.reversed:
            try:
                run_adb(self.flow.adb, self.flow.device, ["reverse", "--remove", f"tcp:{self.port}"])
            except RuntimeError:
                pass
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class MobileFlow:
    def __init__(self, workspace: Path, rounds: int, checkpoint: Path, fresh: bool, until_repeat: bool = False):
        self.workspace = workspace.resolve()
        self.private_root = self.workspace / "boss-career-data" / "mobile-channel"
        self.rounds = rounds
        self.until_repeat = until_repeat
        self.checkpoint_path = checkpoint
        status = mobile_status(self.workspace)
        if status.get("status") != "connected":
            raise RuntimeError(f"手机未连接：{status.get('status')}")
        self.adb = find_adb(ensure_config(self.workspace))
        self.device = status["selectedDevice"]
        self.browser = ensure_config(self.workspace).get("keywordBrowserPackage") or "com.huawei.browser"
        self.sequence = 0
        self.current_source = "startup"
        if fresh or not checkpoint.exists():
            self.checkpoint = {"schemaVersion": 2, "startedAt": now_iso(), "rounds": rounds, "sources": {}}
        else:
            self.checkpoint = load_json(checkpoint)
        configure_checkpoint(self.checkpoint, rounds, until_repeat)
        self.clipboard = ClipboardReader(self)

    def close(self) -> None:
        self.clipboard.close()

    def save(self) -> None:
        self.checkpoint["updatedAt"] = now_iso()
        save_json(self.checkpoint_path, self.checkpoint)

    def capture(self, label: str) -> dict[str, Any]:
        self.sequence += 1
        safe = re.sub(r"[^0-9A-Za-z一-鿿_-]+", "-", self.current_source)[:42]
        return snapshot(self.workspace, None, None, f"full3-{safe}-{self.sequence:04d}-{label}")

    def launch_boss(self) -> None:
        run_adb(self.adb, self.device, ["shell", "monkey", "-p", BOSS_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1"])
        time.sleep(1.5)

    def back(self) -> None:
        run_adb(self.adb, self.device, ["shell", "input", "keyevent", "4"])
        time.sleep(0.8)

    def is_list(self, page: dict[str, Any]) -> bool:
        return bool(self.entries(page)) and not resource_node(page["nodes"], "iv_share")

    def entries(self, page: dict[str, Any]) -> list[dict[str, Any]]:
        nodes = page["nodes"]
        titles = [node for node in nodes if str(node.get("resourceId") or "").endswith("/tv_position_name") and str(node.get("text") or "").strip()]
        companies = [node for node in nodes if str(node.get("resourceId") or "").endswith("/tv_company_name")]
        entries = []
        for index, title in enumerate(sorted(titles, key=lambda item: bounds(item)[1])):
            left, top, right, bottom = bounds(title)
            next_top = bounds(sorted(titles, key=lambda item: bounds(item)[1])[index + 1])[1] if index + 1 < len(titles) else 10**9
            candidates = [node for node in companies if top <= bounds(node)[1] < next_top]
            company = min(candidates, key=lambda item: bounds(item)[1]) if candidates else None
            entries.append({
                "visibleIndex": index + 1,
                "listTitle": clean_title(str(title.get("text") or "")),
                "listCompany": str((company or {}).get("text") or "").strip(),
                "titleNode": title,
            })
        return entries

    def ensure_list(self, tab: str | None = None) -> dict[str, Any]:
        self.launch_boss()
        page = self.capture("ensure-list")
        for _ in range(6):
            ready = self.is_list(page) and (not tab or bool(resource_node(page["nodes"], "scroll_view")))
            if ready:
                break
            # 期望岗位标签只存在于推荐页；搜索列表即使有岗位也必须先返回。
            self.back()
            page = self.capture("back-to-list")
        if not self.is_list(page) or (tab and not resource_node(page["nodes"], "scroll_view")):
            raise RuntimeError("无法确认 BOSS 推荐页岗位列表")
        if tab:
            page = self.select_tab(tab, page)
        return page

    def select_tab(self, tab: str, page: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(5):
            node = next((item for item in page["nodes"] if item.get("text") == tab and bounds(item)[1] < 250), None)
            if node:
                tap_node(self.adb, self.device, node)
                time.sleep(1.5)
                selected = self.capture(f"tab-{tab}")
                if not self.is_list(selected):
                    raise RuntimeError(f"切换 {tab} 后未确认岗位列表")
                return selected
            scroll = resource_node(page["nodes"], "scroll_view")
            if not scroll:
                raise RuntimeError(f"找不到期望岗位标签：{tab}")
            left, top, right, bottom = bounds(scroll)
            y = (top + bottom) // 2
            if tab == "推荐职位":
                start, end = left + 80, right - 40
            else:
                start, end = right - 80, left + 40
            run_adb(self.adb, self.device, ["shell", "input", "swipe", str(start), str(y), str(end), str(y), "450"])
            time.sleep(0.8)
            page = self.capture("scroll-tabs")
        raise RuntimeError(f"多次滑动后仍找不到标签：{tab}")

    def refresh(self) -> dict[str, Any]:
        page = self.capture("before-refresh")
        # 推荐页使用 rv_list，搜索结果页使用 recyclerView_list；其余相似 ID 是筛选栏。
        recycler = resource_node(page["nodes"], "rv_list") or resource_node(page["nodes"], "recyclerView_list")
        if not recycler:
            page = self.recover_list(None)
            recycler = resource_node(page["nodes"], "rv_list") or resource_node(page["nodes"], "recyclerView_list")
        if not recycler:
            raise RuntimeError("刷新前找不到岗位列表")
        left, top, right, bottom = bounds(recycler)
        x = (left + right) // 2
        start = min(top + 140, bottom - 300)
        end = min(top + 980, bottom - 80)
        run_adb(self.adb, self.device, ["shell", "input", "swipe", str(x), str(start), str(x), str(end), "650"])
        time.sleep(2.5)
        refreshed = self.capture("after-refresh")
        if not self.is_list(refreshed):
            raise RuntimeError("下拉刷新后未确认岗位列表")
        return refreshed

    def open_search(self) -> dict[str, Any]:
        self.launch_boss()
        page = self.capture("open-search")
        for _ in range(5):
            if resource_node(page["nodes"], "et_search"):
                return page
            jobs_tab = resource_node(page["nodes"], "cl_tab_1")
            if jobs_tab:
                # 从聊天等主标签页返回时，系统返回键不一定切回职位；显式选择职位标签。
                tap_node(self.adb, self.device, jobs_tab)
                time.sleep(1)
                page = self.capture("jobs-tab-before-search")
            # 已处于搜索结果页时，点击顶部搜索框即可换词，不能再找推荐页右上角图标。
            direct = resource_node(page["nodes"], "constraintLayout_search_input") or resource_node(page["nodes"], "zpui_constraintLayout_search")
            candidates = [direct] if direct else []
            if not candidates:
                for node in page["nodes"]:
                    if not str(node.get("resourceId") or "").endswith("/img_icon"):
                        continue
                    left, top, right, bottom = bounds(node)
                    if top < 250 and left >= 850:
                        candidates.append(node)
            if candidates:
                tap_node(self.adb, self.device, max(candidates, key=lambda item: bounds(item)[0]))
                time.sleep(1)
                page = self.capture("search-page")
                if resource_node(page["nodes"], "et_search"):
                    return page
            else:
                self.back()
                page = self.capture("search-back")
        raise RuntimeError("找不到可用的 BOSS 搜索入口")

    def start_keyword(self, query: str) -> dict[str, Any]:
        self.open_search()
        result = copy_keyword_to_boss(self.workspace, query)
        if not result.get("verified") or result.get("readBack") != query:
            raise RuntimeError(f"关键词回读失败：{result}")
        page = self.capture("keyword-verified-before-submit")
        submit = resource_node(page["nodes"], "tv_search")
        if not submit or field(page["nodes"], "et_search") != query:
            raise RuntimeError("提交前关键词或搜索按钮不一致")
        tap_node(self.adb, self.device, submit)
        time.sleep(2.5)
        results = self.capture("keyword-results")
        if not self.is_list(results):
            visible = "\n".join(node.get("text") or node.get("contentDescription") for node in results["nodes"])
            if "暂无" in visible or "没有相关" in visible:
                return results
            raise RuntimeError(f"搜索后未确认结果列表：{query}")
        return results

    def expand_detail(self) -> tuple[dict[str, Any], dict[str, Any]]:
        initial = self.capture("detail-initial")
        title = clean_title(field(initial["nodes"], "tv_job_name") or field(initial["nodes"], "tv_title"))
        description_node = resource_node(initial["nodes"], "tv_description")
        if not title or not description_node:
            raise RuntimeError("详情页缺少岗位标题或 JD 节点")
        full = initial
        previous_description = ""
        for attempt in range(4):
            description = field(full["nodes"], "tv_description")
            if description and "查看更多" not in description:
                break
            node = resource_node(full["nodes"], "tv_description")
            left, top, right, bottom = bounds(node)
            # “查看更多”在折叠文本末尾。描述框只露出底部一小条时必须先向上滚动；
            # 不能用描述框 top 推算终点，否则 start < end，实机会变成向下滑。
            needs_scroll = (attempt == 0 and (bottom - top < 500 or bottom >= 2100)) or (attempt > 0 and description == previous_description)
            if needs_scroll:
                recycler = resource_node(full["nodes"], "rv_list")
                scroll_bounds = bounds(recycler) if recycler else (0, 0, 1080, 2132)
                scroll_left, scroll_top, scroll_right, scroll_bottom = scroll_bounds
                x = (scroll_left + scroll_right) // 2
                start = min(scroll_bottom - 220, 1900)
                end = max(scroll_top + 300, 900)
                run_adb(self.adb, self.device, ["shell", "input", "swipe", str(x), str(start), str(x), str(end), "500"])
                time.sleep(0.9)
                full = self.capture(f"detail-scrolled-{attempt + 1}")
                node = resource_node(full["nodes"], "tv_description")
                if not node:
                    continue
                left, top, right, bottom = bounds(node)
                scrolled_description = str(node.get("text") or "").strip()
                if len(scrolled_description) >= 30 and "查看更多" not in scrolled_description:
                    break
            tap_x = max(left + 1, right - 105)
            tap_y = max(top + 1, min(bottom - 32, 2090))
            run_adb(self.adb, self.device, ["shell", "input", "tap", str(tap_x), str(tap_y)])
            previous_description = description
            time.sleep(1.2)
            full = self.capture(f"detail-expanded-{attempt + 1}")
        description = field(full["nodes"], "tv_description")
        if len(description) < 30 or "查看更多" in description:
            raise RuntimeError("JD 未确认完整展开")
        return initial, full

    def copy_share_url(self) -> str:
        page = self.capture("detail-before-share")
        share = resource_node(page["nodes"], "iv_share")
        if not share:
            raise RuntimeError("详情页缺少分享按钮")
        tap_node(self.adb, self.device, share)
        time.sleep(0.8)
        sheet = self.capture("share-sheet")
        nodes = sheet["nodes"]
        copy_index = next((index for index, node in enumerate(nodes) if node.get("text") == "复制链接"), None)
        if copy_index is None:
            raise RuntimeError("分享面板没有复制链接")
        icon = next((nodes[index] for index in range(copy_index - 1, -1, -1) if str(nodes[index].get("resourceId") or "").endswith("/iv_share_type")), None)
        target = icon or nodes[copy_index]
        tap_node(self.adb, self.device, target)
        time.sleep(0.8)
        url = self.clipboard.read()
        match = URL_PATTERN.search(url)
        if not match:
            raise RuntimeError(f"分享链接不含真实岗位 ID：{url[:160]}")
        return url.split("?", 1)[0]

    def recover_list(self, tab: str | None) -> dict[str, Any]:
        self.launch_boss()
        page = self.capture("recover-list")
        for _ in range(6):
            if self.is_list(page) and (not tab or resource_node(page["nodes"], "scroll_view")):
                return self.select_tab(tab, page) if tab else page
            self.back()
            page = self.capture("recover-back")
        raise RuntimeError("详情后无法恢复目标岗位列表")

    def scroll_for_company(self, full: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        page = full
        for _ in range(5):
            recycler = resource_node(page["nodes"], "rv_list")
            if not recycler:
                break
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            run_adb(self.adb, self.device, [
                "shell", "input", "swipe", str(x), str(min(bottom - 220, 1900)),
                str(x), str(max(top + 260, 520)), "550",
            ])
            time.sleep(0.9)
            page = self.capture("detail-company-scroll")
            company = field(page["nodes"], "tv_com_name") or field(page["nodes"], "tv_boss_title").split(" • ", 1)[0]
            if company:
                return company, page
        return "", page

    def process_entry(self, entry: dict[str, Any], source: dict[str, Any], tab: str | None) -> dict[str, Any]:
        page = self.ensure_list(tab)
        current_entries = self.entries(page)
        target = next((item for item in current_entries if item["visibleIndex"] == entry["visibleIndex"] and item["listTitle"] == entry["listTitle"]), None)
        if not target:
            target = next((item for item in current_entries if item["listTitle"] == entry["listTitle"]), None)
        if not target and source.get("query"):
            # App 若回退到推荐页，恢复当前关键词结果后再匹配，绝不拿其他岗位顶替。
            page = self.start_keyword(str(source["query"]))
            current_entries = self.entries(page)
            target = next((item for item in current_entries if item["listTitle"] == entry["listTitle"]), None)
        if not target:
            raise RuntimeError(f"返回列表后找不到条目：{entry['listTitle']}")
        tap_node(self.adb, self.device, target["titleNode"])
        time.sleep(1.8)
        initial, full = self.expand_detail()
        detail_company = field(full["nodes"], "tv_com_name") or field(initial["nodes"], "tv_com_name") or field(initial["nodes"], "tv_boss_title").split(" • ", 1)[0]
        company_evidence = "BOSS App 详情页公司字段"
        if not detail_company and not str(entry.get("listCompany") or "").strip():
            detail_company, _ = self.scroll_for_company(full)
            if detail_company:
                company_evidence = "BOSS App 详情页 JD 下方公司字段"
        company = detail_company or str(entry.get("listCompany") or "").strip()
        if not detail_company:
            company_evidence = "BOSS App 列表可见公司名；详情页未提供公司字段，名称可能截断，未补写全名"
        url = self.copy_share_url()
        match = URL_PATTERN.search(url)
        job_id = match.group(1)
        status_text = field(initial["nodes"], "btn_chat") or "未读取到沟通按钮"
        job = {
            "job_id": job_id,
            "title": clean_title(field(initial["nodes"], "tv_job_name") or field(full["nodes"], "tv_title")),
            "company": company,
            "company_evidence": company_evidence,
            "company_name_complete": bool(detail_company),
            "channel": "mobile_app",
            "source": source["sourceName"],
            "query": source.get("query"),
            "expected_job": source.get("expectedJob"),
            "collected": None,
            "applied": None,
            "mobile_captured_at": full["capturedAt"],
            "hr_name": field(initial["nodes"], "tv_boss_name"),
            "description": field(full["nodes"], "tv_description"),
            "location": field(initial["nodes"], "tv_required_location"),
            "salary": field(initial["nodes"], "tv_job_salary"),
            "experience": field(initial["nodes"], "tv_required_work_exp"),
            "education": field(initial["nodes"], "tv_required_degree"),
            "url": url,
            "status_evidence": f"BOSS App 详情按钮为“{status_text}”，不代表已投递。",
        }
        if not job["title"] or not job["company"]:
            raise RuntimeError("详情标题或公司为空")
        self.recover_list(tab)
        return job

    def source_spec(self, key: str) -> dict[str, Any]:
        if key == "recommended_feed":
            return {"key": key, "sourceName": "boss_mobile_recommendations", "query": None, "expectedJob": None, "tab": "推荐职位"}
        if key.startswith("expected:"):
            expected = key.split(":", 1)[1]
            return {"key": key, "sourceName": "boss_expected_job_recommendations", "query": None, "expectedJob": expected, "tab": expected}
        if key.startswith("keyword:"):
            query = key.split(":", 1)[1]
            return {"key": key, "sourceName": "boss_mobile_search", "query": query, "expectedJob": None, "tab": None}
        raise ValueError(key)

    def run_source(self, key: str) -> dict[str, Any]:
        spec = self.source_spec(key)
        self.current_source = key
        source = self.checkpoint["sources"].setdefault(key, {**spec, "status": "in_progress", "rounds": {}, "records": [], "failures": []})
        source.update(spec)
        source["stopReason"] = None
        source["stopRound"] = None
        completed_rounds = [int(number) for number, item in source["rounds"].items() if item.get("status") == "completed"]
        all_rounds_complete = bool(source["rounds"]) and len(completed_rounds) == len(source["rounds"])
        if self.until_repeat and completed_rounds and all_rounds_complete:
            latest = max(completed_rounds)
            repeated = analyze_repeat_round(source, latest)
            if repeated["allJobsRepeated"]:
                visible = sum(item.get("visibleCount", 0) for item in source["rounds"].values())
                expanded = len(source["records"])
                unique = len({item["job_id"] for item in source["records"]})
                failed = sum(item.get("failedCount", 0) for item in source["rounds"].values())
                source["stopReason"] = "all_visible_jobs_repeated"
                source["stopRound"] = latest
                source["status"] = "completed" if not failed else "failed"
                self.save()
                return {"source": key, "status": source["status"], "visible": visible, "expanded": expanded, "unique": unique, "failed": failed, "stopReason": source["stopReason"], "stopRound": latest, "resumed": True}
        elif not self.until_repeat and all(source["rounds"].get(str(number), {}).get("status") == "completed" for number in range(1, self.rounds + 1)):
            visible = sum(item.get("visibleCount", 0) for item in source["rounds"].values())
            expanded = len(source["records"])
            unique = len({item["job_id"] for item in source["records"]})
            source["status"] = "completed"
            self.save()
            return {"source": key, "status": "completed", "visible": visible, "expanded": expanded, "unique": unique, "failed": 0, "resumed": True}
        source["status"] = "in_progress"
        target_note = f"整页真实岗位 ID 重复即停止，安全上限 {self.rounds} 轮" if self.until_repeat else f"固定目标 {self.rounds} 轮"
        update_source(self.workspace, key, "in_progress", source_type=spec["sourceName"], query=spec.get("query"), expected_job=spec.get("expectedJob"), note=f"{target_note}，所有可见条目展开详情")
        self.save()
        page = self.start_keyword(spec["query"]) if spec["query"] else self.ensure_list(spec["tab"])
        for round_number in range(1, self.rounds + 1):
            round_key = str(round_number)
            if round_key in source["rounds"] and source["rounds"][round_key].get("status") == "completed":
                continue
            if round_number > 1:
                page = self.refresh()
            entries = self.entries(page)
            # 失败轮次重跑时替换该轮记录，避免断点续跑重复累计曝光与岗位。
            reset_round_history(source, round_number)
            round_data = {"status": "in_progress", "startedAt": now_iso(), "signature": signature(entries), "visibleCount": len(entries), "entries": []}
            source["rounds"][round_key] = round_data
            self.save()
            for entry in entries:
                record_base = {"visibleIndex": entry["visibleIndex"], "listTitle": entry["listTitle"], "listCompany": entry["listCompany"]}
                last_error = None
                for attempt in range(1, 3):
                    try:
                        job = self.process_entry(entry, source, spec["tab"] if not spec["query"] else None)
                        job["refreshRound"] = round_number
                        job["visibleIndex"] = entry["visibleIndex"]
                        job["listTitle"] = entry["listTitle"]
                        record = {**record_base, "status": "completed", "jobId": job["job_id"], "descriptionChars": len(job["description"]), "attempt": attempt}
                        round_data["entries"].append(record)
                        source["records"].append({"round": round_number, **job})
                        break
                    except KeywordBridgeError:
                        raise
                    except Exception as exc:
                        last_error = str(exc)
                        source["failures"].append({"at": now_iso(), "round": round_number, **record_base, "attempt": attempt, "error": last_error[:800]})
                        self.save()
                        try:
                            self.recover_list(spec["tab"] if not spec["query"] else None)
                        except Exception:
                            pass
                else:
                    round_data["entries"].append({**record_base, "status": "failed", "error": last_error})
                self.save()
                print(json.dumps({"entryProgress": {"source": key, "round": round_number, **round_data["entries"][-1]}}, ensure_ascii=False), flush=True)
            failed = sum(item["status"] == "failed" for item in round_data["entries"])
            round_data["status"] = "completed" if not failed else "failed"
            round_data["completedCount"] = sum(item["status"] == "completed" for item in round_data["entries"])
            round_data["failedCount"] = failed
            round_data["finishedAt"] = now_iso()
            if self.until_repeat:
                repeated = analyze_repeat_round(source, round_number)
                print(json.dumps({"roundProgress": {"source": key, "round": round_number, **repeated}}, ensure_ascii=False), flush=True)
                if repeated["allJobsRepeated"]:
                    source["stopReason"] = "all_visible_jobs_repeated"
                    source["stopRound"] = round_number
            self.save()
            if source.get("stopReason") == "all_visible_jobs_repeated":
                break
        visible = sum(item.get("visibleCount", 0) for item in source["rounds"].values())
        expanded = len(source["records"])
        unique = len({item["job_id"] for item in source["records"]})
        failed = sum(item.get("failedCount", 0) for item in source["rounds"].values())
        if self.until_repeat:
            if source.get("stopReason") != "all_visible_jobs_repeated":
                source["stopReason"] = "max_rounds_reached"
            status = "failed" if failed else ("completed" if source["stopReason"] == "all_visible_jobs_repeated" else "blocked")
        else:
            status = "completed" if not failed and len(source["rounds"]) == self.rounds else "failed"
        source["status"] = status
        error = f"{failed} 个条目详情失败" if failed else (f"达到 {self.rounds} 轮安全上限，仍未出现整页重复岗位" if status == "blocked" else None)
        note = f"实际 {len(source['rounds'])} 轮／上限 {self.rounds}；可见曝光 {visible}，完整详情 {expanded}，来源内唯一岗位 {unique}；停止原因 {source.get('stopReason') or 'fixed_rounds'}"
        update_source(self.workspace, key, status, source_type=spec["sourceName"], query=spec.get("query"), expected_job=spec.get("expectedJob"), counts={"visibleCount": visible, "expandedCount": expanded}, error=error, note=note)
        self.save()
        return {"source": key, "status": status, "visible": visible, "expanded": expanded, "unique": unique, "failed": failed, "stopReason": source.get("stopReason"), "stopRound": source.get("stopRound")}

    def finalize_expected_aggregate(self, keys: list[str]) -> None:
        if not keys or not all(key in self.checkpoint["sources"] for key in keys):
            return
        sources = [self.checkpoint["sources"][key] for key in keys]
        visible = sum(item.get("visibleCount", 0) for source in sources for item in source["rounds"].values())
        expanded = sum(len(source["records"]) for source in sources)
        failed = sum(item.get("failedCount", 0) for source in sources for item in source["rounds"].values())
        complete = all(source.get("status") == "completed" for source in sources) and not failed
        update_source(
            self.workspace, "expected_jobs", "completed" if complete else "failed",
            source_type="boss_expected_job_recommendations",
            counts={"visibleCount": visible, "expandedCount": expanded},
            error=(f"{failed} 个期望岗位条目详情失败" if failed else (None if complete else "期望岗位子来源未全部完成")),
            note=f"{len(keys)} 个期望岗位子来源；可见曝光 {visible}，完整详情 {expanded}",
        )

    def write_jobs(self) -> Path:
        records = []
        for source in self.checkpoint["sources"].values():
            records.extend(source.get("records", []))
        filename = "full-discovery-repeat-jobs.json" if self.until_repeat else f"full-discovery-{self.rounds}rounds-jobs.json"
        output = self.private_root / filename
        save_json(output, records)
        return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3, help="固定轮次模式的目标轮数")
    parser.add_argument("--until-repeat", action="store_true", help="整页真实岗位 ID 均为历史岗位后停止该来源")
    parser.add_argument("--max-rounds", type=int, default=12, help="自适应模式的每来源安全上限")
    parser.add_argument("--source", action="append", help="显式来源，如 recommended_feed、keyword:Unity开发工程师")
    parser.add_argument("--all", action="store_true", help="推荐职位、全部已确认期望岗位和最新 Profile 关键词")
    parser.add_argument("--expected-tab", action="append", help="App 中实际确认的期望岗位标签；逐项提供")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--checkpoint", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    round_limit = args.max_rounds if args.until_repeat else args.rounds
    if round_limit < 1:
        raise ValueError("轮数或安全上限必须至少为 1")
    sources = planned_sources(args.workspace, args.expected_tab) if args.all else (args.source or [])
    if not sources:
        raise ValueError("请指定 --all 或至少一个 --source")
    root = args.workspace.resolve() / "boss-career-data" / "mobile-channel"
    default_name = "full-discovery-repeat-checkpoint.json" if args.until_repeat else f"full-discovery-{args.rounds}rounds-checkpoint.json"
    checkpoint = args.checkpoint or root / default_name
    flow = MobileFlow(args.workspace, round_limit, checkpoint, args.fresh, until_repeat=args.until_repeat)
    results = []
    try:
        for key in sources:
            try:
                result = flow.run_source(key)
                results.append(result)
                print(json.dumps({"progress": result}, ensure_ascii=False), flush=True)
            except Exception as exc:
                results.append({"source": key, "status": "failed", "error": str(exc)})
                try:
                    spec = flow.source_spec(key)
                    update_source(args.workspace, key, "failed", source_type=spec["sourceName"], query=spec.get("query"), expected_job=spec.get("expectedJob"), error=str(exc)[:800])
                except Exception:
                    pass
                print(json.dumps({"progress": results[-1]}, ensure_ascii=False), flush=True)
        flow.finalize_expected_aggregate([key for key in sources if key.startswith("expected:")])
        output = flow.write_jobs()
        print(json.dumps({"ok": all(item["status"] == "completed" for item in results), "output": str(output), "results": results}, ensure_ascii=False, indent=2), flush=True)
        return 0 if all(item["status"] == "completed" for item in results) else 1
    finally:
        flow.close()


if __name__ == "__main__":
    raise SystemExit(main())
