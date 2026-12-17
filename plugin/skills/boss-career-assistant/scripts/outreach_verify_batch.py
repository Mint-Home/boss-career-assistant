#!/usr/bin/env python3
"""Serially verify existing unknown outreach candidates; never starts chats or sends."""
from __future__ import annotations

import argparse
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from typing import Any


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def save(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def import_sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--max-screens", type=int, default=8)
    parser.add_argument("--skip", action="append", default=[], help="Already attempted job_id; do not retry")
    args = parser.parse_args()
    if not 1 <= args.max_screens <= 20:
        parser.error("--max-screens 必须为 1–20")
    workspace = args.workspace.expanduser().resolve()
    data = workspace / "boss-career-data"
    log_path = data / "outreach-verify-batch.json"
    log = load(log_path, {"records": []})
    records = log.setdefault("records", [])
    recorded = {record.get("job_id") for record in records}
    queue = import_sibling("outreach_queue").build_queue(workspace)
    candidates = [item for item in queue.get("items", []) if item.get("status") == "unknown"]
    non_mobile = [item for item in candidates if item.get("channel") != "mobile_app"]
    candidates = [item for item in candidates if item.get("channel") == "mobile_app" and item.get("job_id") not in recorded]
    log.update({
        "startedAt": log.get("startedAt") or now_iso(), "updatedAt": now_iso(),
        "completed": False, "blocked": False, "queueCounts": queue.get("counts"),
        "nonMobileUnknown": [{"job_id": item.get("job_id"), "channel": item.get("channel")} for item in non_mobile],
    })
    for job_id in args.skip:
        item = next((item for item in candidates if item.get("job_id") == job_id), None)
        if item:
            records.append({
                "job_id": job_id, "job_number": item.get("job_number"), "title": item.get("title"),
                "company": item.get("company"), "result": "skipped_previous_failure",
                "reason": "本轮此前精确标题与列表公司未同时匹配，未重复核验", "checkedAt": now_iso(),
            })
            recorded.add(job_id)
    candidates = [item for item in candidates if item.get("job_id") not in recorded]
    save(log_path, log)
    print(json.dumps({"queueCounts": queue.get("counts"), "remainingMobileUnknown": len(candidates), "nonMobileUnknown": len(non_mobile)}, ensure_ascii=False), flush=True)
    script = Path(__file__).resolve().with_name("mobile_outreach.py")
    blocking_terms = ("需要登录", "登录失效", "验证码", "安全验证", "账号异常", "访问受限", "设备未连接", "未连接设备")
    for index, item in enumerate(candidates, 1):
        job_id = str(item["job_id"])
        print(json.dumps({"progress": f"{index}/{len(candidates)}", "job_id": job_id, "job_number": item.get("job_number"), "title": item.get("title")}, ensure_ascii=False), flush=True)
        command = [
            sys.executable, str(script), "verify", "--workspace", str(workspace), "--job-ref", job_id,
            "--max-screens", str(args.max_screens),
        ]
        completed = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=True)
        output = (completed.stdout or "") + (completed.stderr or "")
        parsed = None
        try:
            parsed = json.loads(completed.stdout) if completed.stdout.strip() else None
        except json.JSONDecodeError:
            pass
        record = {
            "job_id": job_id, "job_number": item.get("job_number"), "title": item.get("title"),
            "company": item.get("company"), "returncode": completed.returncode,
            "result": (parsed or {}).get("status") if parsed else "failed",
            "detail": parsed, "error": None if completed.returncode == 0 else output[-3000:],
            "checkedAt": now_iso(),
        }
        records.append(record)
        log["updatedAt"] = now_iso()
        save(log_path, log)
        print(json.dumps({"job_id": job_id, "result": record["result"], "returncode": completed.returncode}, ensure_ascii=False), flush=True)
        if any(term in output for term in blocking_terms):
            log["blocked"] = True
            log["blockReason"] = output[-3000:]
            log["updatedAt"] = now_iso()
            save(log_path, log)
            return 2
    log["completed"] = True
    log["updatedAt"] = now_iso()
    save(log_path, log)
    final_queue = import_sibling("outreach_queue").build_queue(workspace)
    print(json.dumps({"completed": True, "blocked": log["blocked"], "queueCounts": final_queue.get("counts")}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
