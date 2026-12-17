#!/usr/bin/env python3
"""通过临时本地页面复制中文关键词到 BOSS；回读一致前绝不提交搜索。"""

from __future__ import annotations

import argparse
from functools import partial
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

from boss_mobile import capture_ui, ensure_config, find_adb, mobile_status, run_adb

BOSS_PACKAGE = "com.hpbr.bosszhipin"
SEARCH_INPUT = "com.hpbr.bosszhipin:id/et_search"
CLEAR_BUTTON = "com.hpbr.bosszhipin:id/iv_clear"
BROWSER_CANDIDATES = (
    "com.huawei.browser",
    "com.android.chrome",
    "com.microsoft.emmx",
    "com.android.browser",
)
BOUNDS_PATTERN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


class KeywordBridgeError(RuntimeError):
    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.details = details


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def build_keyword_html(query: str) -> str:
    escaped = html.escape(query, quote=True)
    script_value = json.dumps(query, ensure_ascii=False).replace("<", "\\u003c")
    multiline = "\n" in query or "\r" in query
    control = f'<textarea id="keyword" rows="12" inputmode="text" autocomplete="off">{escaped}</textarea>' if multiline else f'<input id="keyword" value="{escaped}" inputmode="text" autocomplete="off">'
    return f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BOSS 只读关键词桥</title>
<style>
body{{font-family:sans-serif;margin:32px;background:#fff;color:#111}}label{{display:block;font-size:22px;margin:18px 0 12px}}input,textarea{{width:95%;font-size:30px;padding:20px;border:3px solid #169c8c;border-radius:8px;background:#fff;color:#111}}
</style>
<label for="keyword">{escaped}</label>
{control}
<script>
const expected = {script_value};
const input = document.getElementById('keyword');
function selectKeyword() {{ input.value = expected; input.focus(); input.select(); }}
input.addEventListener('focus', selectKeyword);
input.addEventListener('click', selectKeyword);
window.addEventListener('load', selectKeyword);
</script>
</html>
"""


def find_node(nodes: list[dict[str, Any]], resource_id: str) -> dict[str, Any] | None:
    return next((node for node in nodes if node.get("resourceId") == resource_id), None)


def tap_node(adb: Path, device: str, node: dict[str, Any]) -> None:
    match = BOUNDS_PATTERN.fullmatch(str(node.get("bounds") or ""))
    if not match:
        raise KeywordBridgeError("invalid_node_bounds", "目标节点缺少有效坐标", node=node)
    left, top, right, bottom = (int(value) for value in match.groups())
    run_adb(adb, device, ["shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2)])


def snapshot(workspace: Path, adb: str | None, device: str | None, label: str) -> dict[str, Any]:
    result = capture_ui(workspace, adb, device, label)
    if not result.get("ok"):
        raise KeywordBridgeError(
            "blocking_ui",
            "页面出现登录、验证或访问限制，已停止关键词操作",
            blockingEvidence=result.get("blockingEvidence", []),
        )
    return result


def select_browser(adb: Path, device: str, requested: str | None) -> str:
    candidates = (requested,) if requested else BROWSER_CANDIDATES
    for package in candidates:
        if not package:
            continue
        output = run_adb(adb, device, ["shell", "pm", "list", "packages", package])
        if f"package:{package}" in output:
            return package
    raise KeywordBridgeError("browser_not_found", "没有可用的系统浏览器", candidates=list(candidates))


def wait_for_keyword_input(
    workspace: Path,
    adb_override: str | None,
    device_override: str | None,
    query: str,
) -> dict[str, Any]:
    for attempt in range(4):
        result = snapshot(workspace, adb_override, device_override, f"keyword-bridge-page-{attempt + 1}")
        node = find_node(result["nodes"], "keyword")
        if node and node.get("text") == query:
            return node
        time.sleep(1)
    raise KeywordBridgeError("keyword_page_not_ready", "浏览器关键词输入框未按预期加载", expected=query)


def copy_keyword_to_boss(
    workspace: Path,
    query: str,
    adb_override: str | None = None,
    device_override: str | None = None,
    browser_package: str | None = None,
) -> dict[str, Any]:
    query = query.strip()
    if not query:
        raise ValueError("关键词不能为空")
    status = mobile_status(workspace, adb_override, device_override)
    if status.get("status") != "connected":
        raise KeywordBridgeError("device_not_ready", f"手机通道未连接：{status.get('status')}")
    adb = find_adb(ensure_config(workspace), adb_override)
    device = status.get("selectedDevice")
    if not adb or not device:
        raise KeywordBridgeError("device_not_ready", "缺少可用的 ADB 或设备")
    config = ensure_config(workspace)
    browser = select_browser(adb, device, browser_package or config.get("keywordBrowserPackage"))

    directory = workspace.expanduser().resolve() / "boss-career-data" / "mobile-channel"
    directory.mkdir(parents=True, exist_ok=True)
    page = directory / "keyword-bridge.html"
    page.write_text(build_keyword_html(query), encoding="utf-8")
    handler = partial(QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    reversed_port = False
    try:
        run_adb(adb, device, ["reverse", f"tcp:{port}", f"tcp:{port}"])
        reversed_port = True
        run_adb(adb, device, [
            "shell", "am", "start",
            "-a", "android.intent.action.VIEW",
            "-d", f"http://127.0.0.1:{port}/keyword-bridge.html",
            "-p", browser,
        ])
        time.sleep(2)
        keyword_node = wait_for_keyword_input(workspace, adb_override, device_override, query)
        tap_node(adb, device, keyword_node)
        time.sleep(0.5)
        run_adb(adb, device, ["shell", "input", "keyevent", "278"])

        run_adb(adb, device, [
            "shell", "monkey", "-p", BOSS_PACKAGE,
            "-c", "android.intent.category.LAUNCHER", "1",
        ])
        time.sleep(2)
        boss_page = snapshot(workspace, adb_override, device_override, "keyword-bridge-boss-before-paste")
        search_node = find_node(boss_page["nodes"], SEARCH_INPUT)
        if not search_node:
            raise KeywordBridgeError("search_input_not_found", "未找到 BOSS 搜索输入框，未提交搜索")
        clear_node = find_node(boss_page["nodes"], CLEAR_BUTTON)
        if str(search_node.get("text") or "").strip() and clear_node:
            tap_node(adb, device, clear_node)
            time.sleep(0.5)
            cleared_page = snapshot(workspace, adb_override, device_override, "keyword-bridge-boss-cleared")
            search_node = find_node(cleared_page["nodes"], SEARCH_INPUT)
            if not search_node or find_node(cleared_page["nodes"], CLEAR_BUTTON):
                raise KeywordBridgeError("search_clear_failed", "清除按钮仍存在，搜索框未确认清空，未粘贴或提交")
        elif str(search_node.get("text") or "").strip() and not clear_node:
            # BOSS 空框会显示历史提示词；没有清除按钮时才把它视为 hint，而非真实输入。
            pass

        tap_node(adb, device, search_node)
        run_adb(adb, device, ["shell", "input", "keyevent", "279"])
        time.sleep(1)
        verified_page = snapshot(workspace, adb_override, device_override, "keyword-bridge-readback")
        verified_node = find_node(verified_page["nodes"], SEARCH_INPUT)
        actual = str((verified_node or {}).get("text") or "").strip()
        if actual != query or not find_node(verified_page["nodes"], CLEAR_BUTTON):
            raise KeywordBridgeError(
                "keyword_readback_mismatch",
                "搜索框文本或真实输入证据不一致，未提交搜索",
                expected=query,
                actual=actual,
                clearControlPresent=bool(find_node(verified_page["nodes"], CLEAR_BUTTON)),
            )
        return {
            "ok": True,
            "channel": "mobile_app",
            "query": query,
            "readBack": actual,
            "verified": True,
            "searchSubmitted": False,
            "browserPackage": browser,
            "captureFile": ensure_config(workspace).get("lastCaptureFile"),
            "readOnly": True,
            "note": "仅完成复制、粘贴与逐字回读；搜索仍需在确认后单独提交。",
        }
    finally:
        if reversed_port:
            try:
                run_adb(adb, device, ["reverse", "--remove", f"tcp:{port}"])
            except RuntimeError:
                pass
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("copy",))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--query", required=True)
    parser.add_argument("--adb")
    parser.add_argument("--device")
    parser.add_argument("--browser")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = copy_keyword_to_boss(args.workspace, args.query, args.adb, args.device, args.browser)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except KeywordBridgeError as exc:
        print(json.dumps({
            "ok": False,
            "errorCode": exc.code,
            "error": str(exc),
            "searchSubmitted": False,
            **exc.details,
        }, ensure_ascii=False), file=sys.stderr)
        return 1
    except Exception as exc:
        print(json.dumps({
            "ok": False,
            "errorCode": "keyword_bridge_error",
            "error": str(exc),
            "searchSubmitted": False,
        }, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
