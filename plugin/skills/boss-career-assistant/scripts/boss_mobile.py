#!/usr/bin/env python3
"""BOSS 手机 App 只读通道：ADB 界面快照、采集计划与岗位合并。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from assistant_data import data_root, discovery_plan, load_json, normalized, save_json
from job_registry import register_jobs
from mobile_run_state import current_run_summary, record_imported_jobs

CHANNEL_ID = "mobile_app"
CONFIG_NAME = "mobile-channel.json"
DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "channel": CHANNEL_ID,
    "transport": "adb_uiautomator",
    "readOnly": True,
    "adbPath": None,
    "deviceSerial": None,
    "status": "waiting_for_device",
    "lastCaptureAt": None,
    "lastImportAt": None,
    "lastImportCount": 0,
    "lastError": None,
}
BLOCKING_TERMS = ("安全验证", "验证码", "滑动验证", "滑块", "账号异常", "访问受限", "登录后")
JOB_FIELDS = (
    "title", "company", "hr_name", "description", "location", "salary",
    "experience", "education", "url", "status_evidence", "expected_job",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def mobile_root(workspace: Path) -> Path:
    return data_root(workspace) / "mobile-channel"


def config_path(workspace: Path) -> Path:
    return data_root(workspace) / CONFIG_NAME


def ensure_config(workspace: Path) -> dict[str, Any]:
    path = config_path(workspace)
    config = {**DEFAULT_CONFIG, **load_json(path, {})}
    if not path.exists():
        save_json(path, config)
    return config


def candidate_adb_paths(config: dict[str, Any]) -> list[Path]:
    candidates: list[Path] = []
    configured = config.get("adbPath")
    if configured:
        candidates.append(Path(str(configured)).expanduser())
    found = shutil.which("adb")
    if found:
        candidates.append(Path(found))
    for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"))
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    unique: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def find_adb(config: dict[str, Any], override: str | None = None) -> Path | None:
    if override:
        path = Path(override).expanduser().resolve()
        return path if path.is_file() else None
    return next((path.resolve() for path in candidate_adb_paths(config) if path.is_file()), None)


def run_adb(adb: Path, device: str | None, arguments: list[str], timeout: int = 8) -> str:
    command = [str(adb)]
    if device:
        command.extend(("-s", device))
    command.extend(arguments)
    # 不让 Windows 当前代码页（常见为 GBK）解码 ADB 的 UTF-8 输出；
    # 单个异常字节也不能中断只读采集，原始错误仍尽量保留。
    completed = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    stdout = (completed.stdout or b"").decode("utf-8", errors="replace")
    stderr = (completed.stderr or b"").decode("utf-8", errors="replace")
    if completed.returncode != 0:
        message = (stderr or stdout or "ADB 命令失败").strip()
        raise RuntimeError(message[:500])
    return stdout


def connected_devices(adb: Path) -> list[str]:
    output = run_adb(adb, None, ["devices"])
    devices: list[str] = []
    for line in output.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def mobile_status(workspace: Path, adb_override: str | None = None, device_override: str | None = None) -> dict[str, Any]:
    config = ensure_config(workspace)
    adb = find_adb(config, adb_override)
    devices: list[str] = []
    error: str | None = None
    if adb:
        try:
            devices = connected_devices(adb)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
    selected = device_override or config.get("deviceSerial")
    if selected and selected not in devices:
        selected = None
    if not selected and len(devices) == 1:
        selected = devices[0]
    if not config.get("enabled", True):
        state = "disabled"
    elif not adb:
        state = "adb_not_found"
    elif error:
        state = "connection_error"
    elif not devices:
        state = "waiting_for_device"
    elif not selected:
        state = "device_selection_required"
    else:
        state = "connected"
    config.update({
        "adbPath": str(adb) if adb else config.get("adbPath"),
        "deviceSerial": selected,
        "status": state,
        "lastCheckedAt": now_iso(),
        "lastError": error,
    })
    save_json(config_path(workspace), config)
    return {
        "ok": state in {"connected", "disabled", "adb_not_found", "waiting_for_device", "device_selection_required"},
        "channel": CHANNEL_ID,
        "status": state,
        "adbFound": bool(adb),
        "devices": devices,
        "selectedDevice": selected,
        "readOnly": True,
        "userActionRequired": state in {"connection_error", "device_selection_required"},
        "error": error,
        "activeRun": current_run_summary(workspace),
        "config": config,
    }


def mobile_plan(workspace: Path) -> dict[str, Any]:
    config = ensure_config(workspace)
    base = discovery_plan(workspace)
    plan = {
        "ok": True,
        "channel": CHANNEL_ID,
        "enabled": bool(config.get("enabled", True)),
        "mode": "same_profile_and_expected_job_feeds_as_pc_web",
        "candidateSource": base["candidateSource"],
        "preferredPoolInfluencesDiscovery": False,
        "cityFilterAtSearch": False,
        "cityScoringAfterJobDetail": True,
        "searchQueue": base["searchQueue"],
        "searches": base["searches"],
        "standardWorkflow": [
            "用户在 PC 上的安卓环境自行登录 BOSS App，插件不读取或保存凭证",
            "逐个执行 Profile 全国岗位方向与账号期望岗位纯推荐，不使用偏好池扩展搜索",
            "通过真实 UI 快照确认列表与岗位详情；遇到登录、验证码或访问限制立即暂停",
            "只导入真实岗位 ID 或规范化 URL，合并 PC Web 与手机 App 来源后统一去重、初筛和语义评分",
        ],
    }
    save_json(mobile_root(workspace) / "discovery-plan.json", plan)
    return plan


def parse_ui_nodes(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    nodes: list[dict[str, Any]] = []
    for index, element in enumerate(root.iter("node")):
        text = element.attrib.get("text", "").strip()
        description = element.attrib.get("content-desc", "").strip()
        resource_id = element.attrib.get("resource-id", "").strip()
        if not (text or description or resource_id):
            continue
        nodes.append({
            "nodeId": f"n{index}",
            "text": text,
            "contentDescription": description,
            "resourceId": resource_id,
            "className": element.attrib.get("class", ""),
            "bounds": element.attrib.get("bounds", ""),
            "clickable": element.attrib.get("clickable") == "true",
            "enabled": element.attrib.get("enabled") == "true",
        })
    return nodes


def capture_ui(workspace: Path, adb_override: str | None, device_override: str | None, label: str | None) -> dict[str, Any]:
    status = mobile_status(workspace, adb_override, device_override)
    if status["status"] != "connected":
        raise RuntimeError(f"手机通道未连接：{status['status']}")
    adb = find_adb(ensure_config(workspace), adb_override)
    device = status["selectedDevice"]
    if not adb or not device:
        raise RuntimeError("缺少可用的 ADB 或设备")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # ADB for Windows 在部分中文区域设置下会把 Unicode 本地路径错误转码。
    # 证据目录只保留 ASCII；中文来源语义仍完整保存在 checkpoint 与 capture.json。
    raw_label = str(label or "screen")
    ascii_label = re.sub(r"[^0-9A-Za-z_-]+", "-", raw_label).strip("-")[:36]
    digest = hashlib.sha256(raw_label.encode("utf-8")).hexdigest()[:10]
    safe_label = f"{ascii_label or 'screen'}-{digest}"
    target_dir = mobile_root(workspace) / "captures" / f"{stamp}-{safe_label}"
    target_dir.mkdir(parents=True, exist_ok=False)
    remote = "/sdcard/kimi_boss_readonly_ui.xml"
    local_xml = target_dir / "ui.xml"
    try:
        run_adb(adb, device, ["shell", "uiautomator", "dump", remote])
        run_adb(adb, device, ["pull", remote, str(local_xml)])
        nodes = parse_ui_nodes(local_xml.read_text(encoding="utf-8-sig"))
    except (RuntimeError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        config = ensure_config(workspace)
        config.update({"status": "capture_failed", "lastError": str(exc)[:500], "lastCaptureAt": now_iso()})
        save_json(config_path(workspace), config)
        raise
    visible_text = "\n".join(node["text"] or node["contentDescription"] for node in nodes)
    blockers = [term for term in BLOCKING_TERMS if term in visible_text]
    result = {
        "ok": not blockers,
        "channel": CHANNEL_ID,
        "capturedAt": now_iso(),
        "device": device,
        "readOnly": True,
        "nodeCount": len(nodes),
        "nodes": nodes,
        "userActionRequired": bool(blockers),
        "blockingEvidence": blockers,
        "note": "仅保存当前界面可见文本、无障碍标识和布局，不保存账号凭证或聊天正文。",
    }
    save_json(target_dir / "capture.json", result)
    config = ensure_config(workspace)
    config.update({
        "status": "needs_user_action" if blockers else "connected",
        "lastCaptureAt": result["capturedAt"],
        "lastCaptureFile": str(target_dir / "capture.json"),
        "lastError": "；".join(blockers) if blockers else None,
    })
    save_json(config_path(workspace), config)
    return result


def canonical_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("岗位 URL 必须是有效的 HTTP(S) 地址")
    return urlunsplit(("https", parsed.netloc.lower(), parsed.path, "", ""))


def string_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        values = [values]
    result: list[str] = []
    for value in values:
        label = str(value or "").strip()
        if label and label not in result:
            result.append(label)
    return result


def normalize_mobile_job(raw: dict[str, Any], imported_at: str) -> dict[str, Any]:
    title = str(raw.get("title") or "").strip()
    if not title:
        raise ValueError("手机岗位缺少 title")
    url = canonical_url(raw.get("url"))
    job_id = str(raw.get("job_id") or "").strip() or url
    if not job_id:
        raise ValueError(f"手机岗位“{title}”缺少真实 job_id 或可规范化 URL")
    source = str(raw.get("source") or "boss_mobile_app").strip()
    query = raw.get("query")
    queries = string_list(raw.get("queries") or query or raw.get("expected_job") or source)
    job: dict[str, Any] = {
        "job_id": job_id,
        "title": title,
        "company": str(raw.get("company") or "").strip(),
        "channel": CHANNEL_ID,
        "channels": [CHANNEL_ID],
        "source": source,
        "sources": [source],
        "query": query,
        "queries": queries,
        "collected": raw.get("collected") if isinstance(raw.get("collected"), bool) else None,
        "applied": raw.get("applied") if isinstance(raw.get("applied"), bool) else None,
        "mobile_captured_at": raw.get("captured_at") or imported_at,
    }
    for field in JOB_FIELDS:
        if field in raw:
            job[field] = raw[field]
    if url:
        job["url"] = url
    return job


def merge_job(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = {**existing}
    for field in JOB_FIELDS:
        value = incoming.get(field)
        if value is not None and (value != "" or not merged.get(field)):
            merged[field] = value
    for field in ("collected", "applied"):
        if incoming.get(field) is not None:
            merged[field] = incoming[field]
    merged["channels"] = string_list(existing.get("channels") or existing.get("channel") or "pc_web")
    merged["channels"] = string_list(merged["channels"] + [CHANNEL_ID])
    merged["sources"] = string_list(existing.get("sources") or existing.get("source") or "boss_pc_web")
    merged["sources"] = string_list(merged["sources"] + incoming.get("sources", []))
    merged["queries"] = string_list(existing.get("queries") or existing.get("query") or existing.get("source"))
    merged["queries"] = string_list(merged["queries"] + incoming.get("queries", []))
    merged["channel"] = merged["channels"][0]
    merged["source"] = merged["sources"][0]
    merged["mobile_captured_at"] = incoming.get("mobile_captured_at")
    return merged


def import_mobile_jobs(workspace: Path, input_path: Path) -> dict[str, Any]:
    imported_at = now_iso()
    payload = load_json(input_path.expanduser().resolve())
    records = payload.get("jobs") if isinstance(payload, dict) else payload
    if not isinstance(records, list):
        raise ValueError("手机岗位输入必须是 JSON 数组，或包含 jobs 数组的对象")
    normalized_jobs: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            errors.append({"index": index, "error": "岗位记录必须是对象"})
            continue
        try:
            normalized_jobs.append(normalize_mobile_job(raw, imported_at))
        except ValueError as exc:
            errors.append({"index": index, "title": raw.get("title"), "error": str(exc)})
    jobs_path = data_root(workspace) / "jobs.json"
    existing_jobs = load_json(jobs_path, [])
    if not isinstance(existing_jobs, list):
        raise ValueError("jobs.json 必须是数组")
    merged_by_id: dict[str, dict[str, Any]] = {}
    preserved_jobs: list[Any] = []
    for existing in existing_jobs:
        if not isinstance(existing, dict):
            preserved_jobs.append(existing)
            continue
        job = dict(existing)
        identity = str(job.get("job_id") or "").strip()
        if not identity:
            try:
                identity = canonical_url(job.get("url"))
            except ValueError:
                identity = ""
        if not identity:
            preserved_jobs.append(job)
            continue
        job["job_id"] = identity
        merged_by_id[identity] = job
    added = 0
    updated = 0
    for job in normalized_jobs:
        job_id = str(job["job_id"])
        if job_id in merged_by_id:
            merged_by_id[job_id] = merge_job(merged_by_id[job_id], job)
            updated += 1
        else:
            merged_by_id[job_id] = job
            added += 1
    merged_jobs = list(merged_by_id.values()) + preserved_jobs
    save_json(jobs_path, merged_jobs)
    register_jobs(workspace, merged_jobs)
    save_json(mobile_root(workspace) / "imported-jobs.json", normalized_jobs)
    config = ensure_config(workspace)
    config.update({"lastImportAt": imported_at, "lastImportCount": len(normalized_jobs), "lastImportErrors": errors})
    save_json(config_path(workspace), config)
    run_summary = record_imported_jobs(workspace, normalized_jobs)
    return {
        "ok": not errors,
        "channel": CHANNEL_ID,
        "input": str(input_path.expanduser().resolve()),
        "output": str(jobs_path),
        "receivedCount": len(records),
        "validCount": len(normalized_jobs),
        "addedCount": added,
        "updatedCount": updated,
        "mergedJobCount": len(merged_jobs),
        "errors": errors,
        "runStatus": run_summary["overallStatus"],
        "partial": run_summary["isPartial"],
        "sourceCoverage": run_summary,
        "note": "岗位已汇入统一评分队列；来源合并不会额外加分，也不会自动收藏或投递。partial=true 时不得宣称全流程完成。",
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "plan", "capture", "import"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--adb")
    parser.add_argument("--device")
    parser.add_argument("--label")
    parser.add_argument("--input", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "status":
            result = mobile_status(args.workspace, args.adb, args.device)
        elif args.command == "plan":
            result = mobile_plan(args.workspace)
        elif args.command == "capture":
            result = capture_ui(args.workspace, args.adb, args.device, args.label)
        else:
            if not args.input:
                raise ValueError("import 需要 --input 指向真实手机岗位 JSON")
            result = import_mobile_jobs(args.workspace, args.input)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "channel": CHANNEL_ID, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
