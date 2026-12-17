#!/usr/bin/env python3
"""当次明确授权后的手机逐岗投递；定位只读，写操作分阶段且失败关闭。"""
from __future__ import annotations

import argparse
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
import xml.etree.ElementTree as ET

from assistant_data import load_json, non_intern_salary_violation, save_json
from boss_mobile import ensure_config, run_adb
from job_registry import resolve_job_reference
from mobile_full_discovery import MobileFlow, bounds, clean_title, field, resource_node, tap_node
from mobile_keyword_bridge import QuietHandler, build_keyword_html, find_node
from outreach_state import (
    assert_new_send_attempt, company_matches, mark_send_attempt, media_approval_ready,
    merge_search_success, normalized, now_iso, plan_pdf_attachment_rotation, query_candidates,
    record_search_failure, required_send_sides, send_sides_complete,
)

CITIES = {"上海", "北京", "杭州", "深圳", "广州", "长沙", "成都", "武汉", "南京", "苏州", "西安"}
SEARCH_TAB_LABELS = {"职位", "公司", "AI问闪闪", "综合排序", "筛选", "行业"}
WRITE_COMMANDS = {"prepare", "album", "send-png", "paste", "send-greeting", "prepare-pdf", "send-pdf"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_title(value: Any) -> str:
    text = str(value or "").strip()
    while True:
        cleaned = clean_title(text)
        if cleaned == text:
            return normalized(cleaned)
        text = cleaned


def detail_fields(page: dict[str, Any]) -> dict[str, Any]:
    nodes = page["nodes"]
    return {
        "title": clean_title(field(nodes, "tv_job_name") or field(nodes, "tv_title")),
        "company": field(nodes, "tv_com_name") or str(field(nodes, "tv_boss_title") or "").split(" • ", 1)[0],
        "hr": field(nodes, "tv_boss_name"),
        "chatButton": field(nodes, "btn_youxuan") or field(nodes, "btn_chat") or field(nodes, "btn_continue_chat"),
    }


def chat_fields(page: dict[str, Any]) -> dict[str, Any]:
    nodes = page["nodes"]
    return {
        "title": clean_title(field(nodes, "tv_position_name")),
        "company": field(nodes, "tv_company_name") or str(field(nodes, "tv_sub_title") or "").split(" · ", 1)[0],
        "hr": field(nodes, "tv_title"),
    }


def chat_company_matches(actual: Any, item: dict[str, Any], status: dict[str, Any]) -> bool:
    locator = status.get("locator") or {}
    expected = [locator.get("listCompany"), status.get("company"), item.get("company")]
    return any(company_matches(actual, candidate) for candidate in expected if candidate)


def greeting_send_point(input_node: dict[str, Any], ui_xml_path: str | Path) -> tuple[int, int]:
    """从原始无障碍 XML 唯一定位发送纸飞机；页面结构不明时禁止盲点。"""
    try:
        root = ET.parse(ui_xml_path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise RuntimeError("发送前原始界面 XML 缺失或无法解析") from exc
    nodes = [dict(node.attrib) for node in root.iter("node")]
    emotions = [node for node in nodes if str(node.get("resource-id") or "").endswith("/mEmotionView")]
    if len(emotions) != 1:
        raise RuntimeError("发送前表情按钮缺失或不唯一")
    emotion_left, emotion_top, emotion_right, emotion_bottom = bounds(emotions[0])
    input_left, input_top, input_right, input_bottom = bounds(input_node)
    candidates: list[tuple[int, int]] = []
    for node in nodes:
        if (node.get("resource-id") or node.get("class") != "android.widget.ImageView"
                or node.get("clickable") != "true" or node.get("enabled") != "true"):
            continue
        try:
            left, top, right, bottom = bounds(node)
        except (KeyError, ValueError):
            continue
        vertically_aligned = abs(top - emotion_top) <= 24 and abs(bottom - emotion_bottom) <= 24
        input_aligned = left >= input_right and top >= input_top - 24 and bottom <= input_bottom + 48
        if left >= emotion_right and right > left and vertically_aligned and input_aligned:
            candidates.append(((left + right) // 2, (top + bottom) // 2))
    if len(candidates) != 1:
        raise RuntimeError("发送纸飞机节点缺失或不唯一，禁止盲点")
    send_x, send_y = candidates[0]
    if not (input_left < send_x and emotion_left < send_x):
        raise RuntimeError("发送纸飞机与输入框相对位置异常")
    return send_x, send_y


class OutreachSession:
    def __init__(self, workspace: Path, job_ref: str):
        self.workspace = workspace.expanduser().resolve()
        self.data = self.workspace / "boss-career-data"
        self.job_id, self.job_number = resolve_job_reference(self.workspace, job_ref)
        jobs = load_json(self.data / "jobs.json", [])
        self.job = next((item for item in jobs if str(item.get("job_id")) == self.job_id), None)
        if not self.job:
            raise RuntimeError("jobs.json 中不存在目标真实岗位")
        self.evidence_dir = self.data / "outreach-evidence" / self.job_number
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        checkpoint = self.data / "mobile-channel" / f"outreach-{self.job_number}-checkpoint.json"
        self.flow = MobileFlow(self.workspace, 1, checkpoint, True)
        self.flow.current_source = f"outreach-{self.job_number}"
        self.results_path = self.data / "outreach-results.json"
        self.results = load_json(self.results_path, {"jobs": {}}) or {"jobs": {}}
        self.results.setdefault("jobs", {})

    def close(self) -> None:
        self.flow.close()

    def capture_path(self) -> str:
        return str(ensure_config(self.workspace).get("lastCaptureFile") or "")

    def screenshot(self, name: str) -> str:
        path = self.evidence_dir / f"{name}.png"
        with path.open("wb") as handle:
            subprocess.run([str(self.flow.adb), "-s", self.flow.device, "exec-out", "screencap", "-p"], stdout=handle, check=True)
        return str(path)

    def status(self) -> dict[str, Any]:
        payload = load_json(self.data / "job-chat-status.json", {"jobs": {}}) or {"jobs": {}}
        return (payload.get("jobs", {}) or {}).get(self.job_id, {}) or {}

    def save_status(self, status: dict[str, Any]) -> None:
        payload = load_json(self.data / "job-chat-status.json", {"jobs": {}}) or {"jobs": {}}
        payload.setdefault("jobs", {})[self.job_id] = status
        save_json(self.data / "job-chat-status.json", payload)

    def result(self) -> dict[str, Any]:
        result = self.results["jobs"].setdefault(self.job_id, {
            "job_id": self.job_id, "job_number": self.job_number, "channel": "mobile_app",
            "title": self.job.get("title"), "company": self.job.get("company"),
            "pngSent": False, "greetingSent": False, "pdfSent": False, "evidence": {}, "errors": [],
        })
        result.update({"job_number": self.job_number, "updatedAt": now_iso()})
        return result

    def save_result(self) -> None:
        self.results["updatedAt"] = now_iso()
        save_json(self.results_path, self.results)

    def ready_item(self) -> dict[str, Any]:
        queue = load_json(self.data / "outreach-queue.json", {}) or {}
        return next((item for item in queue.get("items", []) if item.get("job_id") == self.job_id and item.get("status") == "ready"), None) or (_ for _ in ()).throw(RuntimeError("目标不在当前 ready 沟通队列"))

    def pdf_item(self) -> dict[str, Any]:
        """为已打开会话补发 PDF，或为标准队列的最后一步提供同一验收门槛。"""
        manifest = load_json(self.data / "resume-generation-manifest.mobile_app.json", {}) or {}
        entry = next((item for item in manifest.get("generated", []) if str(item.get("job_id")) == self.job_id), None)
        if not entry:
            raise RuntimeError("找不到该岗位的简历生成与验收记录")
        validation = entry.get("validation") or {}
        if not (validation.get("docxGatePassed") and validation.get("pdfInspectPassed") and validation.get("visualReviewed")):
            raise RuntimeError("PDF 正式验收或视觉验收未通过")
        pdf = Path(str(entry.get("pdf") or ""))
        if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
            raise RuntimeError("该岗位的本地 PDF 不存在")
        status = self.status()
        if not status.get("identityVerified") or not status.get("hr_name"):
            raise RuntimeError("PDF 发送前缺少岗位级身份与 HR 证据")
        return {"job_id": self.job_id, "title": self.job.get("title"), "company": self.job.get("company"),
                "pdf": str(pdf.resolve()), "locator": status.get("locator") or {}}

    def authorize(self, args: argparse.Namespace) -> None:
        if args.authorize_send != self.job_id:
            raise RuntimeError("写操作必须在本次命令中用 --authorize-send 明确绑定真实 job_id")
        profile = load_json(self.data / "profile.json", {}) or {}
        if (profile.get("outreach") or {}).get("enabled") is not False:
            raise RuntimeError("持久 outreach.enabled 必须为 false")
        salary_reason = non_intern_salary_violation(self.job, profile)
        if salary_reason:
            raise RuntimeError(salary_reason + "；禁止发送")
        queue = load_json(self.data / "outreach-queue.json", {}) or {}
        if queue.get("persistentOutreachEnabled") is not False:
            raise RuntimeError("沟通队列持久授权必须为 false")

    def switch_city(self, page: dict[str, Any], city: str) -> dict[str, Any]:
        if not city:
            return page
        # 优先识别顶部筛选栏的城市 tab；当前城市不在内置列表时也不能误点下方技能“不限”。
        def find_city_node(current: dict[str, Any]):
            found = next((item for item in current["nodes"] if (
                str(item.get("resourceId") or "").endswith("/tv_tab_label")
                and str(item.get("text") or "").strip() not in SEARCH_TAB_LABELS
                and 350 <= bounds(item)[1] < 650
            )), None)
            return found or next((item for item in current["nodes"] if (
                str(item.get("resourceId") or "").endswith("/tv_label")
                and item.get("text") in CITIES | {"不限"} and bounds(item)[1] < 650
            )), None)

        # BOSS 可能在搜索后自动进入“AI 问闪闪”；点击前重读页面并先回到职位列表。
        time.sleep(1.5)
        page = self.flow.capture("city-before-tap")
        node = find_city_node(page)
        if not node:
            position_tab = next((item for item in page["nodes"] if (
                str(item.get("resourceId") or "").endswith("/tv_tab_label")
                and item.get("text") == "职位" and bounds(item)[1] < 400
            )), None)
            if position_tab:
                tap_node(self.flow.adb, self.flow.device, position_tab)
                time.sleep(2)
                page = self.flow.capture("city-position-results")
                node = find_city_node(page)
        if not node:
            raise RuntimeError("搜索职位列表缺少城市筛选，可能仍停留在 AI 问答页")
        if node.get("text") == city:
            return page
        switch = None
        sheet = page
        for city_attempt in range(2):
            tap_node(self.flow.adb, self.flow.device, node)
            for attempt in range(6):
                time.sleep(1)
                sheet = self.flow.capture(f"city-selector-{city_attempt + 1}-wait-{attempt + 1}")
                switch = resource_node(sheet["nodes"], "tv_btn_action")
                if switch:
                    break
            if switch:
                break
            # AI 回答可能异步覆盖城市弹层；覆盖已发生后回到职位页再试一次。
            position_tab = next((item for item in sheet["nodes"] if (
                str(item.get("resourceId") or "").endswith("/tv_tab_label")
                and item.get("text") == "职位" and bounds(item)[1] < 400
            )), None)
            if not position_tab or city_attempt == 1:
                break
            tap_node(self.flow.adb, self.flow.device, position_tab)
            time.sleep(2)
            page = self.flow.capture("city-position-recovered")
            node = find_city_node(page)
            if not node:
                break
            if node.get("text") == city:
                return page
        if not switch:
            visible = "｜".join(str(item.get("text") or "") for item in sheet["nodes"] if item.get("text"))[:240]
            raise RuntimeError(f"城市筛选缺少切换城市按钮：{visible}")
        tap_node(self.flow.adb, self.flow.device, switch)
        time.sleep(1)
        cities = self.flow.capture("all-cities")
        target = None
        seen_city_sets = set()
        for screen in range(16):
            target = next((item for item in cities["nodes"] if item.get("text") == city and str(item.get("resourceId") or "").endswith("/btn_city")), None)
            if target:
                break
            city_list = resource_node(cities["nodes"], "list_view")
            if not city_list:
                break
            visible = tuple(sorted(str(item.get("text") or "") for item in cities["nodes"] if str(item.get("resourceId") or "").endswith("/btn_city")))
            if visible in seen_city_sets:
                break
            seen_city_sets.add(visible)
            left, top, right, bottom = bounds(city_list)
            x = (left + right) // 2
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "swipe", str(x), str(bottom - 180), str(x), str(top + 320), "650"])
            time.sleep(1.0)
            cities = self.flow.capture("all-cities-scroll")
        if not target:
            raise RuntimeError(f"城市列表 16 屏内未找到{city}")
        tap_node(self.flow.adb, self.flow.device, target)
        time.sleep(2.5)
        return self.flow.capture("target-city-results")

    def find_target(self, args: argparse.Namespace) -> tuple[dict[str, Any] | None, dict[str, Any], list[dict[str, Any]], dict[str, str]]:
        status = self.status()
        cached = (status.get("locator") or {}).get("pendingSearch") or status.get("locator") or {}
        candidate = query_candidates(self.job, cached)[0]
        query = args.query or candidate["query"]
        city = args.city or candidate.get("city") or ""
        list_company = args.list_company or candidate.get("listCompany") or self.job.get("company") or ""
        self.flow.launch_boss()
        results = self.flow.start_keyword(query)
        results = self.switch_city(results, city)
        for _ in range(args.max_screens):
            entries = self.flow.entries(results)
            target = next((item for item in entries if canonical_title(item["listTitle"]) == canonical_title(self.job["title"]) and company_matches(item["listCompany"], list_company)), None)
            if target:
                return target, results, entries, {"query": query, "city": city, "listCompany": list_company}
            recycler = resource_node(results["nodes"], "recyclerView_list")
            if not recycler:
                break
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "swipe", str(x), str(bottom - 220), str(x), str(top + 320), "650"])
            time.sleep(1.5)
            results = self.flow.capture("search-scroll")
        return None, results, self.flow.entries(results), {"query": query, "city": city, "listCompany": list_company}

    def target_hr(self, page: dict[str, Any], entries: list[dict[str, Any]], target: dict[str, Any]) -> str:
        ordered = sorted(entries, key=lambda item: bounds(item["titleNode"])[1])
        index = next(i for i, item in enumerate(ordered) if item is target)
        top = bounds(target["titleNode"])[1]
        next_top = bounds(ordered[index + 1]["titleNode"])[1] if index + 1 < len(ordered) else 10**9
        employers = [item for item in page["nodes"] if str(item.get("resourceId") or "").endswith("/tv_employer") and top <= bounds(item)[1] < next_top]
        if len(employers) != 1:
            raise RuntimeError("目标条目 HR 无法唯一对应，停止核验")
        text = str(employers[0].get("text") or "").strip()
        return text.split(" · ", 1)[0].strip()

    def locate(self, args: argparse.Namespace) -> dict[str, Any]:
        target, page, entries, search = self.find_target(args)
        status = self.status() or {"job_id": self.job_id, "title": self.job.get("title"), "company": self.job.get("company")}
        locator = status.get("locator") or {}
        if not target:
            status["locator"] = record_search_failure(locator, {**search, "evidenceCapture": self.capture_path()})
            self.save_status(status)
            return {"job_id": self.job_id, "job_number": self.job_number, "targetFound": False, "search": search, "captureFile": self.capture_path()}
        hr = self.target_hr(page, entries, target)
        locator["pendingSearch"] = {**search, "hrName": hr, "evidenceCapture": self.capture_path()}
        status["locator"] = locator
        self.save_status(status)
        return {"job_id": self.job_id, "job_number": self.job_number, "targetFound": True, "search": search, "hr": hr, "captureFile": self.capture_path()}

    def verify(self, args: argparse.Namespace) -> dict[str, Any]:
        target, page, entries, search = self.find_target(args)
        if not target:
            status = self.status() or {"job_id": self.job_id}
            status["locator"] = record_search_failure(status.get("locator") or {}, {**search, "evidenceCapture": self.capture_path()})
            self.save_status(status)
            raise RuntimeError("精确标题与列表公司未同时匹配，停止定位")
        hr = self.target_hr(page, entries, target)
        if args.hr and args.hr != hr:
            raise RuntimeError("目标条目 HR 与指定值不一致")
        list_capture = self.capture_path()
        tap_node(self.flow.adb, self.flow.device, target["titleNode"])
        time.sleep(2)
        initial, full = self.flow.expand_detail()
        initial_fields = detail_fields(initial)
        if canonical_title(initial_fields["title"]) != canonical_title(self.job["title"]):
            raise RuntimeError("详情标题与目标岗位不一致")
        company = initial_fields["company"] or detail_fields(full)["company"]
        company_page = full
        if not company:
            company, company_page = self.flow.scroll_for_company(full)
        expected_company = args.company_contains or self.job.get("company") or ""
        if expected_company not in company and expected_company not in json.dumps(company_page["nodes"], ensure_ascii=False):
            raise RuntimeError("详情公司主体未复核")
        detail_hr = initial_fields["hr"] or detail_fields(full)["hr"]
        if detail_hr and ((args.hr and detail_hr != args.hr) or detail_hr != hr):
            raise RuntimeError("详情 HR 与目标条目 HR 不一致")
        # 部分新版详情页不展示 HR；保留列表唯一 HR 证据，prepare 打开会话后还会核对。
        url = self.flow.copy_share_url()
        if self.job_id not in url:
            raise RuntimeError(f"分享链接 job_id 与目标不一致：期望 {self.job_id}，实际 {url}")
        final = self.flow.capture("detail-final")
        button = initial_fields["chatButton"] or detail_fields(final)["chatButton"]
        state = "uncontacted" if button == "立即沟通" else "contacted" if button == "继续沟通" else "unknown"
        locator = merge_search_success(self.status().get("locator") or {}, {
            **search, "canonicalUrl": url, "detailCompany": company, "hrName": hr, "evidenceCapture": list_capture,
        })
        locator.pop("pendingSearch", None)
        record = {
            "job_id": self.job_id, "job_number": self.job_number, "title": self.job["title"],
            "company": company or self.job["company"], "hr_name": hr, "status": state,
            "identityVerified": True, "checkedAt": now_iso(), "locator": locator,
            "evidence": {"url": url, "chatButton": button, "listHrEvidence": f"{hr}（目标条目）", "detailHrEvidence": detail_hr or "详情页未展示 HR；已核对目标条目唯一 HR，会话内将再次复核", "listCapture": list_capture, "detailCapture": self.capture_path(), "companyEvidence": company},
        }
        self.save_status(record)
        return {"job_id": self.job_id, "job_number": self.job_number, "status": state, "hr": hr, "company": company, "url": url, "chatButton": button}

    def push_png(self, item: dict[str, Any], result: dict[str, Any]) -> str:
        source = Path(item["png"])
        if not source.is_file():
            raise RuntimeError("本地简历 PNG 不存在")
        remote = f"/sdcard/Pictures/BOSSOutreach/{self.job_number}-{self.job_id}.png"
        run_adb(self.flow.adb, self.flow.device, ["shell", "mkdir", "-p", "/sdcard/Pictures/BOSSOutreach"])
        run_adb(self.flow.adb, self.flow.device, ["push", str(source), remote])
        listing = run_adb(self.flow.adb, self.flow.device, ["shell", "ls", "-l", remote])
        if str(source.stat().st_size) not in listing:
            raise RuntimeError("手机端 PNG 文件大小核验失败")
        result.update({"pngPushed": True, "pngSha256": sha256(source), "remotePng": remote})
        result["evidence"]["pngPush"] = {"at": now_iso(), "remote": remote, "bytes": source.stat().st_size, "sha256": result["pngSha256"]}
        self.save_result()
        return remote

    def push_pdf(self, item: dict[str, Any], result: dict[str, Any]) -> str:
        source = Path(item["pdf"])
        if not source.is_file() or source.suffix.lower() != ".pdf":
            raise RuntimeError("本地简历 PDF 不存在")
        remote = f"/sdcard/Download/BOSSOutreach/{source.name}"
        run_adb(self.flow.adb, self.flow.device, ["shell", "mkdir", "-p", "/sdcard/Download/BOSSOutreach"])
        run_adb(self.flow.adb, self.flow.device, ["push", str(source), remote])
        # adb shell 会再次拆分参数；含空格的中文文件名必须保留 shell 引号。
        listing = run_adb(self.flow.adb, self.flow.device, ["shell", "ls", "-l", f'"{remote}"'])
        if str(source.stat().st_size) not in listing:
            raise RuntimeError("手机端 PDF 文件大小核验失败")
        result.update({"pdfPushed": True, "pdfSha256": sha256(source), "pdfBytes": source.stat().st_size, "remotePdf": remote})
        result["evidence"]["pdfPush"] = {"at": now_iso(), "remote": remote, "bytes": source.stat().st_size, "sha256": result["pdfSha256"]}
        self.save_result()
        return remote

    def prepare(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        item = self.ready_item()
        status = self.status()
        if status.get("status") != "uncontacted" or not status.get("identityVerified"):
            raise RuntimeError("岗位级未沟通或身份门槛不满足")
        result = self.result()
        assert_new_send_attempt(result, "png")
        if result.get("greetingSent"):
            raise RuntimeError("文案已送达，禁止重新准备")
        remote = self.push_png(item, result)
        profile = load_json(self.data / "profile.json", {}) or {}
        if "pdf" in required_send_sides(profile.get("outreach") or {}):
            assert_new_send_attempt(result, "pdf")
            self.push_pdf(item, result)
        run_adb(self.flow.adb, self.flow.device, ["shell", "touch", remote])
        run_adb(self.flow.adb, self.flow.device, ["shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", f"file://{remote}"])
        time.sleep(1.5)
        self.flow.launch_boss()
        detail = self.flow.capture("before-open-chat")
        fields = detail_fields(detail)
        if canonical_title(fields["title"]) != canonical_title(item["title"]):
            raise RuntimeError("沟通前当前详情不是目标岗位")
        button = (resource_node(detail["nodes"], "btn_youxuan") or resource_node(detail["nodes"], "btn_chat")
                  or resource_node(detail["nodes"], "btn_continue_chat"))
        button_text = str((button or {}).get("text") or "").strip()
        empty_chat_verified = (status.get("evidence") or {}).get("emptyChatVerified") is True
        if not button or button_text not in {"立即沟通", "继续沟通"}:
            raise RuntimeError("沟通按钮既不是立即沟通，也不是已核验空会话的继续沟通")
        if button_text == "继续沟通" and not empty_chat_verified:
            raise RuntimeError("继续沟通只有在岗位级空会话证据明确时才可按未投递处理")
        tap_node(self.flow.adb, self.flow.device, button)
        time.sleep(2.5)
        chat = self.flow.capture("chat-opened")
        chat_identity = chat_fields(chat)
        if (canonical_title(chat_identity["title"]) != canonical_title(item["title"])
                or chat_identity["hr"] != status.get("hr_name")
                or not chat_company_matches(chat_identity["company"], item, status)):
            raise RuntimeError("新会话岗位卡、公司或 HR 与目标不一致")
        result["chatOpened"] = True
        result["mediaApproval"] = {"approved": False}
        result["evidence"]["chatOpened"] = {"at": now_iso(), "captureFile": self.capture_path(), "identity": chat_identity}
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "chat": chat_identity}

    def reopen_chat(self, item: dict[str, Any], status: dict[str, Any]) -> dict[str, Any]:
        run_adb(self.flow.adb, self.flow.device, ["shell", "am", "force-stop", "com.hpbr.bosszhipin"])
        self.flow.launch_boss()
        main = self.flow.capture("main-after-restart")
        tab = resource_node(main["nodes"], "cl_tab_3")
        if not tab:
            # BOSS 可能直接恢复刚才的目标会话，而不是返回底部标签首页。
            # 只有岗位卡、HR 与公司全部匹配时才沿用；否则仍然失败关闭。
            current = chat_fields(main)
            if (canonical_title(current["title"]) == canonical_title(item["title"])
                    and current["hr"] == status["hr_name"]
                    and chat_company_matches(current["company"], item, status)):
                return current
            raise RuntimeError("重启后未找到消息标签，且当前页面不是已核验的目标会话")
        tap_node(self.flow.adb, self.flow.device, tab)
        time.sleep(1.8)
        target = None
        for screen in range(12):
            messages = self.flow.capture("message-list" if screen == 0 else "message-list-scroll")
            target = next((node for node in messages["nodes"] if str(node.get("resourceId") or "").endswith("/tv_name") and node.get("text") == status["hr_name"]), None)
            if target:
                break
            recycler = resource_node(messages["nodes"], "recyclerView")
            if not recycler:
                raise RuntimeError("消息列表缺少可滚动列表节点")
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "swipe", str(x), str(bottom - 180), str(x), str(top + 360), "650"])
            time.sleep(1.2)
        if not target:
            raise RuntimeError("消息列表 12 屏内未找到目标 HR 会话")
        tap_node(self.flow.adb, self.flow.device, target)
        time.sleep(1.8)
        chat = self.flow.capture("reopened-chat")
        fields = chat_fields(chat)
        for history_screen in range(6):
            if fields["title"]:
                break
            recycler = resource_node(chat["nodes"], "mRecycleView")
            if not recycler:
                break
            left, top, right, bottom = bounds(recycler)
            x = (left + right) // 2
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "swipe", str(x), str(top + 120), str(x), str(bottom - 120), "650"])
            time.sleep(1)
            chat = self.flow.capture("reopened-chat-history")
            fields = chat_fields(chat)
        if (canonical_title(fields["title"]) != canonical_title(item["title"]) or fields["hr"] != status["hr_name"]
                or not chat_company_matches(fields["company"], item, status)):
            raise RuntimeError("重进会话岗位卡、公司或 HR 不一致")
        return fields

    def album(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        item = self.ready_item()
        status = self.status()
        result = self.result()
        assert_new_send_attempt(result, "png")
        if not result.get("pngPushed") or not result.get("chatOpened"):
            raise RuntimeError("请先完成 prepare")
        fields = self.reopen_chat(item, status)
        if args.company_contains and args.company_contains not in str(fields["company"]):
            raise RuntimeError("重进会话公司不一致")
        chat = self.flow.capture("attachment-before")
        more = resource_node(chat["nodes"], "mMoreIcon")
        if not more:
            raise RuntimeError("会话缺少附件入口")
        tap_node(self.flow.adb, self.flow.device, more)
        time.sleep(0.8)
        panel = self.flow.capture("attachment-panel")
        image = next((node for node in panel["nodes"] if node.get("text") == "图片"), None)
        if not image:
            raise RuntimeError("附件面板缺少图片")
        tap_node(self.flow.adb, self.flow.device, image)
        time.sleep(0.8)
        chooser = self.flow.capture("image-chooser")
        gallery = next((node for node in chooser["nodes"] if node.get("text") == "相册图片"), None)
        if not gallery:
            raise RuntimeError("图片入口缺少相册图片")
        tap_node(self.flow.adb, self.flow.device, gallery)
        time.sleep(2.2)
        album = self.flow.capture("album")
        if not resource_node(album["nodes"], "button_preview"):
            raise RuntimeError("未进入图片选择页")
        result["mediaEvidence"] = {"albumScreenshot": self.screenshot("album")}
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, **result["mediaEvidence"]}

    def preview(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        self.ready_item()
        result = self.result()
        if not (result.get("mediaEvidence") or {}).get("albumScreenshot"):
            raise RuntimeError("请先完成 album 并检查首图")
        page = self.flow.capture("album-before-preview")
        if not resource_node(page["nodes"], "button_preview"):
            raise RuntimeError("当前不是图片选择页")
        run_adb(self.flow.adb, self.flow.device, ["shell", "input", "tap", "135", "420"])
        time.sleep(1.5)
        preview = self.flow.capture("first-image-preview")
        if not resource_node(preview["nodes"], "bigImageView"):
            raise RuntimeError("未打开首张图片预览")
        result["mediaEvidence"]["previewScreenshot"] = self.screenshot("preview")
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "previewScreenshot": result["mediaEvidence"]["previewScreenshot"]}

    def original(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        self.ready_item()
        result = self.result()
        evidence = result.get("mediaEvidence") or {}
        if not evidence.get("previewScreenshot"):
            raise RuntimeError("请先完成 preview 并检查简历内容")
        page = self.flow.capture("before-original")
        check = resource_node(page["nodes"], "check_view")
        original_layout = resource_node(page["nodes"], "originalLayout")
        if not check or not original_layout or not resource_node(page["nodes"], "bigImageView"):
            raise RuntimeError("预览页图片选择或原图控件不完整")
        tap_node(self.flow.adb, self.flow.device, original_layout)
        time.sleep(0.8)
        tap_node(self.flow.adb, self.flow.device, check)
        time.sleep(0.8)
        selected = self.flow.capture("original-selected")
        apply_button = resource_node(selected["nodes"], "button_apply")
        if not apply_button or not re.fullmatch(r"确定[（(]1[）)]", str(apply_button.get("text") or "").strip()):
            raise RuntimeError("原图和图片选择后确定数量不是 1")
        evidence["originalScreenshot"] = self.screenshot("original")
        evidence["applyLabel"] = apply_button.get("text")
        result["mediaEvidence"] = evidence
        result["mediaApproval"] = {"approved": False}
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "originalScreenshot": evidence["originalScreenshot"], "apply": evidence["applyLabel"]}

    def approve_media(self, args: argparse.Namespace) -> dict[str, Any]:
        if args.approve_media != self.job_id:
            raise RuntimeError("视觉批准必须绑定真实 job_id")
        result = self.result()
        evidence = result.get("mediaEvidence") or {}
        required = ("albumScreenshot", "previewScreenshot", "originalScreenshot")
        missing = [field for field in required if not evidence.get(field) or not Path(evidence[field]).is_file()]
        if missing or evidence.get("applyLabel") not in {"确定(1)", "确定（1）"}:
            raise RuntimeError(f"媒体视觉证据不完整：{missing}")
        result["mediaApproval"] = {"approved": True, "approvedAt": now_iso(), **{field: evidence[field] for field in required}}
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "mediaApproved": True}

    def send_png(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        self.ready_item()
        result = self.result()
        assert_new_send_attempt(result, "png")
        if not media_approval_ready(result):
            raise RuntimeError("必须先看首图、预览、原图截图并执行 approve-media")
        before = self.flow.capture("before-png-apply")
        apply_button = resource_node(before["nodes"], "button_apply")
        if not apply_button or not re.fullmatch(r"确定[（(]1[）)]", str(apply_button.get("text") or "").strip()):
            raise RuntimeError("发送前图片和原图选择数量未确认")
        mark_send_attempt(result, "png")
        self.save_result()  # 点击前先落盘，异常后禁止盲目重试。
        tap_node(self.flow.adb, self.flow.device, apply_button)
        time.sleep(4)
        self.flow.capture("after-png-apply")
        result["evidence"]["pngLastCapture"] = self.capture_path()
        result["evidence"]["pngScreenshot"] = self.screenshot("png-after-attempt")
        self.save_result()
        return self.check_delivery(args)

    def greeting_text(self, item: dict[str, Any]) -> str:
        return Path(item["greeting"]).read_text(encoding="utf-8-sig").split("\n\n（仅保存，未发送）", 1)[0].strip()

    def paste(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        item = self.ready_item()
        result = self.result()
        if not result.get("pngSent"):
            raise RuntimeError("仅允许在 PNG 已送达后粘贴文案")
        assert_new_send_attempt(result, "greeting")
        greeting = self.greeting_text(item)
        directory = self.data / "mobile-channel"
        page_path = directory / "keyword-bridge.html"
        page_path.write_text(build_keyword_html(greeting), encoding="utf-8")
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(directory)))
        port = int(server.server_address[1])
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            run_adb(self.flow.adb, self.flow.device, ["reverse", f"tcp:{port}", f"tcp:{port}"])
            run_adb(self.flow.adb, self.flow.device, ["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", f"http://127.0.0.1:{port}/keyword-bridge.html", "-p", self.flow.browser])
            time.sleep(2)
            browser = self.flow.capture("greeting-copy-page")
            keyword = find_node(browser["nodes"], "keyword")
            if not keyword or keyword.get("text") != greeting:
                raise RuntimeError("文案复制页未逐字加载")
            tap_node(self.flow.adb, self.flow.device, keyword)
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "keyevent", "278"])
            self.flow.launch_boss()
            chat = self.flow.capture("chat-before-paste")
            input_node = resource_node(chat["nodes"], "editText_with_scrollbar")
            if not input_node:
                raise RuntimeError("会话输入框未找到")
            tap_node(self.flow.adb, self.flow.device, input_node)
            run_adb(self.flow.adb, self.flow.device, ["shell", "input", "keyevent", "279"])
            time.sleep(1)
            pasted = self.flow.capture("greeting-readback")
            actual = str((resource_node(pasted["nodes"], "editText_with_scrollbar") or {}).get("text") or "").strip()
            if actual != greeting:
                raise RuntimeError("打招呼语逐字回读不一致")
            result["evidence"]["greetingReadback"] = {"captureFile": self.capture_path(), "screenshot": self.screenshot("greeting-readback"), "verified": True}
            self.save_result()
            return {"job_id": self.job_id, "job_number": self.job_number, "verified": True}
        finally:
            run_adb(self.flow.adb, self.flow.device, ["reverse", "--remove", f"tcp:{port}"])
            server.shutdown()
            server.server_close()

    def send_greeting(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        item = self.ready_item()
        result = self.result()
        if not result.get("pngSent"):
            raise RuntimeError("仅允许在 PNG 已送达后发送文案")
        assert_new_send_attempt(result, "greeting")
        greeting = self.greeting_text(item)
        before = self.flow.capture("before-greeting-send")
        input_node = resource_node(before["nodes"], "editText_with_scrollbar")
        if not input_node or str(input_node.get("text") or "").strip() != greeting:
            raise RuntimeError("发送前输入框文案与目标不一致")
        ui_xml = Path(self.capture_path()).with_name("ui.xml")
        send_x, send_y = greeting_send_point(input_node, ui_xml)
        result["evidence"]["greetingSendTarget"] = {"x": send_x, "y": send_y, "captureFile": self.capture_path()}
        mark_send_attempt(result, "greeting")
        self.save_result()  # 点击前先落盘。
        run_adb(self.flow.adb, self.flow.device, ["shell", "input", "tap", str(send_x), str(send_y)])
        time.sleep(3)
        self.flow.capture("after-greeting-send")
        result["evidence"]["greetingLastCapture"] = self.capture_path()
        result["evidence"]["greetingScreenshot"] = self.screenshot("greeting-after-attempt")
        self.save_result()
        return self.check_delivery(args)

    @staticmethod
    def pdf_attachments(page: dict[str, Any]) -> list[dict[str, Any]]:
        """按当前选择器的真实顺序提取文件名和更新时间，不沿用历史坐标。"""
        nodes = page.get("nodes") or []
        names = [node for node in nodes if str(node.get("resourceId") or "").endswith("/mResumeName") and node.get("text")]
        infos = [node for node in nodes if str(node.get("resourceId") or "").endswith("/mResumeInfo")]
        attachments = []
        for index, name in enumerate(sorted(names, key=lambda node: bounds(node)[1]), 1):
            left, top, right, bottom = bounds(name)
            candidates = [node for node in infos if bounds(node)[1] >= top and bounds(node)[1] <= bottom + 120]
            info = min(candidates, key=lambda node: bounds(node)[1]) if candidates else None
            attachments.append({"name": str(name.get("text") or "").strip(), "slot": index,
                                "updatedAt": str((info or {}).get("text") or "").replace("更新于", "").strip()})
        return attachments

    def prepare_pdf(self, args: argparse.Namespace) -> dict[str, Any]:
        """推送 PDF、核验会话并生成附件计划；本步骤不删除、不上传、不发送。"""
        self.authorize(args)
        item = self.pdf_item()
        result = self.result()
        assert_new_send_attempt(result, "pdf")
        status = self.status()
        pdf_only_contacted = status.get("status") == "contacted" and status.get("identityVerified") is True
        if not (result.get("pngSent") and result.get("greetingSent")) and not pdf_only_contacted:
            raise RuntimeError("新沟通须先送达 PNG 与打招呼语；只有已核验的既有会话可单独补发 PDF")
        if not result.get("pdfPushed"):
            self.push_pdf(item, result)
        current = self.flow.capture("pdf-current-chat")
        fields = chat_fields(current)
        identity_ok = (fields.get("hr") == status.get("hr_name")
                       and chat_company_matches(fields.get("company"), item, status)
                       and (not fields.get("title") or canonical_title(fields.get("title")) == canonical_title(item.get("title"))))
        if not identity_ok:
            self.reopen_chat(item, status)
            current = self.flow.capture("pdf-reopened-chat")
        picker = current
        if not any(node.get("text") == "请选择要发送的简历" for node in picker.get("nodes", [])):
            send_resume = [node for node in current.get("nodes", [])
                           if str(node.get("resourceId") or "").endswith("/mTextView") and node.get("text") == "发简历"]
            if len(send_resume) != 1:
                if any(node.get("text") == "请求中" for node in current.get("nodes", [])):
                    raise RuntimeError("简历请求仍在处理中，禁止重复点击")
                raise RuntimeError("当前已核验会话缺少唯一“发简历”入口")
            tap_node(self.flow.adb, self.flow.device, send_resume[0])
            time.sleep(1.5)
            picker = self.flow.capture("pdf-resume-picker")
        if not any(node.get("text") == "请选择要发送的简历" for node in picker.get("nodes", [])):
            raise RuntimeError("未进入 PDF 简历选择器")
        attachments = self.pdf_attachments(picker)
        profile = load_json(self.data / "profile.json", {}) or {}
        rotation = (profile.get("outreach") or {}).get("pdf_attachment_rotation") or {}
        plan = plan_pdf_attachment_rotation(attachments, Path(item["pdf"]).name,
                                            int(rotation.get("next_slot", 1)), int(rotation.get("max_attachments", 3)))
        result["evidence"]["pdfUpload"] = {
            "at": now_iso(), "localPdf": item["pdf"], "identity": chat_fields(current),
            "pickerCapture": self.capture_path(), "pickerScreenshot": self.screenshot("pdf-picker"),
            "attachments": attachments, "attachmentRotation": plan,
        }
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "pdfPushed": True,
                "attachments": attachments, "rotation": plan,
                "next": "按计划复核文件名并删除／上传；实际预览后再 approve-pdf，最后 send-pdf"}

    def capture_pdf_preview(self, args: argparse.Namespace) -> dict[str, Any]:
        """只保存实际上传后的预览证据，不替 Agent 做视觉批准。"""
        item = self.pdf_item()
        result = self.result()
        page = self.flow.capture("pdf-upload-preview")
        screenshot = self.screenshot("pdf-upload-preview")
        result.setdefault("evidence", {}).setdefault("pdfUpload", {}).update({
            "previewCapture": self.capture_path(), "previewScreenshot": screenshot,
            "savedAttachmentName": Path(item["pdf"]).name,
        })
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "previewScreenshot": screenshot}

    def approve_pdf(self, args: argparse.Namespace) -> dict[str, Any]:
        if args.approve_pdf != self.job_id:
            raise RuntimeError("PDF 视觉批准必须绑定真实 job_id")
        item = self.pdf_item()
        result = self.result()
        upload = (result.get("evidence") or {}).get("pdfUpload") or {}
        preview = upload.get("previewScreenshot")
        if not preview or not Path(preview).is_file():
            raise RuntimeError("缺少已实际查看的 PDF 上传预览截图")
        picker = self.flow.capture("pdf-approval-picker")
        expected = Path(item["pdf"]).name
        if sum(node.get("text") == expected for node in picker.get("nodes", [])) != 1:
            raise RuntimeError("附件库中目标 PDF 文件名缺失或不唯一")
        result["pdfUploaded"] = True
        result["pdfApproval"] = {"approved": True, "approvedAt": now_iso(), "previewScreenshot": preview,
                                 "captureFile": self.capture_path()}
        plan = upload.get("attachmentRotation") or {}
        if plan.get("action") == "replace_sequential_slot":
            upload["attachmentRotation"] = {**plan, "deleted": plan.get("deleteName"),
                                             "authorizedByUser": True, "verifiedAt": now_iso()}
            result["evidence"]["pdfUpload"] = upload
            profile_path = self.data / "profile.json"
            profile = load_json(profile_path, {}) or {}
            profile.setdefault("outreach", {}).setdefault("pdf_attachment_rotation", {})["next_slot"] = plan["nextSlot"]
            save_json(profile_path, profile)
        self.save_result()
        return {"job_id": self.job_id, "job_number": self.job_number, "pdfApproved": True}

    def send_pdf(self, args: argparse.Namespace) -> dict[str, Any]:
        self.authorize(args)
        item = self.pdf_item()
        result = self.result()
        assert_new_send_attempt(result, "pdf")
        if not result.get("pdfUploaded") or not (result.get("pdfApproval") or {}).get("approved"):
            raise RuntimeError("必须先上传 PDF、实际查看预览并执行 approve-pdf")
        before = self.flow.capture("before-pdf-send")
        expected = Path(item["pdf"]).name
        names = [node for node in before.get("nodes", [])
                 if str(node.get("resourceId") or "").endswith("/mResumeName") and node.get("text") == expected]
        if len(names) != 1 or not any(node.get("text") == "请选择要发送的简历" for node in before.get("nodes", [])):
            raise RuntimeError("发送前目标 PDF 卡片缺失或不唯一")
        left, top, right, bottom = bounds(names[0])
        cards = [node for node in before.get("nodes", [])
                 if str(node.get("resourceId") or "").endswith("/linearLayout5")
                 and bounds(node)[1] <= top and bounds(node)[3] >= bottom]
        if len(cards) != 1:
            raise RuntimeError("目标 PDF 的可点击卡片无法唯一定位")
        mark_send_attempt(result, "pdf")
        self.save_result()  # 点击前先落盘；请求中或异常后只允许 check-delivery。
        tap_node(self.flow.adb, self.flow.device, cards[0])
        time.sleep(4)
        self.flow.capture("after-pdf-send")
        result["evidence"]["pdfLastCapture"] = self.capture_path()
        result["evidence"]["pdfScreenshot"] = self.screenshot("pdf-after-attempt")
        self.save_result()
        return self.check_delivery(args)

    def retry_greeting(self, args: argparse.Namespace) -> dict[str, Any]:
        """本次授权下重试未送达文案；仅在有前次未送达证据时恢复被重启清空的草稿。"""
        self.authorize(args)
        item = self.ready_item()
        result = self.result()
        previous_attempt = result.get("greetingAttemptedAt")
        if not previous_attempt or result.get("greetingSent") or not result.get("pngSent"):
            raise RuntimeError("仅允许重试已有尝试、PNG 已送达且文案尚未送达的岗位")
        status = self.status()
        if not status.get("identityVerified") or not status.get("hr_name"):
            raise RuntimeError("文案重试前缺少已核验身份或 HR 证据")
        identity = self.reopen_chat(item, status)
        before = self.flow.capture("before-greeting-retry")
        input_node = resource_node(before["nodes"], "editText_with_scrollbar")
        greeting = self.greeting_text(item)
        actual = str((input_node or {}).get("text") or "").strip()
        previous_delivery = (result.get("evidence") or {}).get("greetingDelivery") or {}
        restore_draft = actual in {"", "介绍自己回复率更高哦~"} and previous_delivery.get("inputRestored") is False
        if actual != greeting and not restore_draft:
            raise RuntimeError("重试前输入框不是该岗位尚未送达的原始草稿")
        if restore_draft and any(str(node.get("text") or "").strip() == greeting for node in before["nodes"]):
            raise RuntimeError("当前会话已出现相同文案，禁止恢复草稿后重复发送")
        result.setdefault("greetingRetryHistory", []).append({
            "previousAttemptedAt": previous_attempt,
            "reauthorizedAt": now_iso(),
            "identity": identity,
            "captureFile": self.capture_path(),
            "restoredDraft": restore_draft,
        })
        result["greetingAttemptedAt"] = None
        self.save_result()
        if restore_draft:
            self.paste(args)
        return self.send_greeting(args)

    def reopen(self, args: argparse.Namespace) -> dict[str, Any]:
        """只读重进已核验会话；不创建会话、不粘贴、不发送。"""
        item = self.ready_item()
        status = self.status()
        if not status.get("identityVerified") or not status.get("hr_name"):
            raise RuntimeError("重进会话前缺少已核验身份或 HR 证据")
        fields = self.reopen_chat(item, status)
        return {"job_id": self.job_id, "job_number": self.job_number, "chat": fields, "captureFile": self.capture_path()}

    def check_delivery(self, args: argparse.Namespace) -> dict[str, Any]:
        result = self.result()
        pdf_only = False
        try:
            item = self.ready_item()
        except RuntimeError:
            if not result.get("pdfAttemptedAt"):
                raise
            item = self.pdf_item()  # 已联系会话只允许补核验 PDF，不重走 PNG／文案。
            pdf_only = True
        page = self.flow.capture("delivery-recheck")
        statuses = [node for node in page["nodes"] if str(node.get("resourceId") or "").endswith("/mMsgTvStatus") and node.get("text") in {"送达", "已读"}]
        photo = resource_node(page["nodes"], "iv_content_photo")
        if result.get("pngAttemptedAt") and not result.get("pngSent"):
            result["pngSent"] = bool(photo and statuses)
            if result["pngSent"]:
                result["pngSentAt"] = page.get("capturedAt") or now_iso()
                result["lastError"] = None
            result["evidence"]["pngDelivery"] = {"captureFile": self.capture_path(), "photoVisible": bool(photo), "delivered": bool(statuses)}
        if not pdf_only and (item.get("greeting") or result.get("greetingAttemptedAt")):
            greeting = self.greeting_text(item)
            message = next((node for node in page["nodes"] if str(node.get("text") or "").strip() == greeting), None)
            restored = resource_node(page["nodes"], "editText_with_scrollbar")
            restored_text = str((restored or {}).get("text") or "").strip()
            delivered_near = bool(message) and any(bounds(status)[1] >= bounds(message)[1] for status in statuses)
            if result.get("greetingAttemptedAt") and not result.get("greetingSent"):
                result["greetingSent"] = bool(message and restored_text != greeting and delivered_near)
                if result["greetingSent"]:
                    result["greetingSentAt"] = page.get("capturedAt") or now_iso()
                    result["lastError"] = None
                result["evidence"]["greetingDelivery"] = {"captureFile": self.capture_path(), "messageVisibleExact": bool(message), "inputRestored": restored_text != greeting, "deliveredNearMessage": delivered_near}
        request_pending = any(node.get("text") == "请求中" for node in page["nodes"])
        # 对方已主动索要简历时，响应后可能保留“发简历”文字，仅在右上角新增绿色状态图标。
        # 该分支只适用于已核验既有会话的 PDF-only 补发，且必须有本岗上传与预览证据。
        recipient_response_status = bool(pdf_only and any(
            str(node.get("resourceId") or "").endswith("/mStatusView") for node in page["nodes"]
        ))
        if result.get("pdfAttemptedAt") and not result.get("pdfSent"):
            upload = (result.get("evidence") or {}).get("pdfUpload") or {}
            pdf_path = item.get("pdf") or upload.get("localPdf") or ""
            expected = Path(pdf_path).name if pdf_path else ""
            picker_visible = any(node.get("text") == "请选择要发送的简历" for node in page["nodes"])
            pdf_message = next((node for node in page["nodes"] if expected and expected in str(node.get("text") or "")
                                and not picker_visible and bounds(node)[1] < 1400), None)
            pdf_delivered_near = bool(pdf_message) and any(bounds(status)[1] >= bounds(pdf_message)[1] - 100 for status in statuses)
            request_submitted = bool((request_pending or recipient_response_status)
                                     and result.get("pdfUploaded") and upload.get("previewScreenshot"))
            result["pdfSent"] = bool((pdf_message and pdf_delivered_near) or request_submitted)
            if result["pdfSent"]:
                result["pdfSentAt"] = page.get("capturedAt") or now_iso()
                result["lastError"] = None
                if request_submitted:
                    result["pdfRequestSubmittedAt"] = result["pdfSentAt"]
            result["evidence"]["pdfDelivery"] = {
                "captureFile": self.capture_path(), "expectedFileName": expected,
                "attachmentVisible": bool(pdf_message), "deliveredNearAttachment": pdf_delivered_near,
                "requestStillPending": request_pending, "requestSubmitted": request_submitted,
                "recipientResponseStatusIcon": recipient_response_status,
                "completionBasis": ("recipient_request_response_status" if recipient_response_status else
                                    "request_submitted_waiting_recipient_confirmation" if request_submitted else "attachment_delivery"),
            }
            result["evidence"]["pdfScreenshot"] = self.screenshot("pdf-after-attempt")
        if result.get("pdfSent"):
            result["pdfRequestPendingConfirmation"] = request_pending
        self.save_result()
        if result.get("greetingSent"):
            status = self.status()
            status["status"] = "contacted"
            status["checkedAt"] = now_iso()
            status.setdefault("evidence", {})["contactedCapture"] = self.capture_path()
            self.save_status(status)
        profile = load_json(self.data / "profile.json", {}) or {}
        complete = result.get("pdfSent") is True if pdf_only else send_sides_complete(result, profile.get("outreach") or {})
        return {"job_id": self.job_id, "job_number": self.job_number,
                "pngSent": bool(result.get("pngSent")), "greetingSent": bool(result.get("greetingSent")),
                "pdfSent": bool(result.get("pdfSent")),
                "pdfRequestPendingConfirmation": bool(result.get("pdfRequestPendingConfirmation")),
                "complete": complete, "needsVisualRecheck": not complete}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["locate", "verify", "prepare", "album", "preview", "original", "approve-media", "send-png", "paste", "send-greeting", "prepare-pdf", "capture-pdf-preview", "approve-pdf", "send-pdf", "retry-greeting", "reopen", "check-delivery"])
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--job-ref", required=True, help="真实 job_id 或稳定 J000001 编号")
    parser.add_argument("--query")
    parser.add_argument("--city")
    parser.add_argument("--list-company")
    parser.add_argument("--company-contains", default="")
    parser.add_argument("--hr")
    parser.add_argument("--max-screens", type=int, default=8)
    parser.add_argument("--authorize-send", help="本次写操作授权；必须等于目标真实 job_id")
    parser.add_argument("--approve-media", help="看过三张截图后的本次视觉批准；必须等于真实 job_id")
    parser.add_argument("--approve-pdf", help="看过 PDF 上传预览后的本次视觉批准；必须等于真实 job_id")
    args = parser.parse_args()
    if not 1 <= args.max_screens <= 20:
        parser.error("--max-screens 必须为 1–20")
    session = OutreachSession(args.workspace, args.job_ref)
    try:
        handlers = {
            "locate": session.locate, "verify": session.verify, "prepare": session.prepare,
            "album": session.album, "preview": session.preview, "original": session.original,
            "approve-media": session.approve_media, "send-png": session.send_png,
            "paste": session.paste, "send-greeting": session.send_greeting,
            "prepare-pdf": session.prepare_pdf, "capture-pdf-preview": session.capture_pdf_preview,
            "approve-pdf": session.approve_pdf, "send-pdf": session.send_pdf,
            "retry-greeting": session.retry_greeting, "reopen": session.reopen, "check-delivery": session.check_delivery,
        }
        result = handlers[args.command](args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
