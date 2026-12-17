#!/usr/bin/env python3
"""Exhaustive, job-by-job outreach coverage without autonomous sending.

Commands:
  precheck             Verify every non-sent recommended job on the phone.
  filter-resume-input  Keep only live-verified uncontacted jobs for generation.
  audit                Reconcile generation gates and real delivery evidence.

This module never sends media or greetings and never changes outreach.enabled.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from outreach_state import required_send_sides, send_sides_complete

TERMINAL_PRECHECK = {"already_sent", "contacted_skip", "uncontacted", "unknown", "verify_failed"}
ARTIFACTS = ("html", "docx", "pdf", "png", "summary", "greeting")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def excluded_ids(profile: dict[str, Any]) -> set[str]:
    exclusions = profile.get("recommendation_exclusions") or {}
    if isinstance(exclusions, list):
        return {str(item.get("job_id")) for item in exclusions if isinstance(item, dict)}
    return set(exclusions.keys())


def build_candidates(workspace: Path, minimum: float | None = None) -> tuple[list[dict[str, Any]], float]:
    data = workspace / "boss-career-data"
    recommendations = load(data / "recommendations.json", [])
    profile = load(data / "profile.json", {})
    outreach = profile.get("outreach") or {}
    excluded = excluded_ids(profile)
    results = load(data / "outreach-results.json", {"jobs": {}}).get("jobs", {})
    threshold = float(minimum if minimum is not None else outreach.get("minimum_score", 60))
    candidates = []
    for rec in recommendations:
        job_id = str(rec.get("job_id") or "")
        if not job_id or rec.get("channel") != "mobile_app":
            continue
        if not rec.get("eligible") or not rec.get("recommended") or rec.get("semantic_status") != "complete":
            continue
        if float(rec.get("score") or 0) < threshold or job_id in excluded or rec.get("recommendation_excluded"):
            continue
        previous = results.get(job_id) or {}
        already_sent = send_sides_complete(previous, outreach)
        candidates.append({
            "job_id": job_id, "title": rec.get("title"), "company": rec.get("company"),
            "score": rec.get("score"), "requiredComponents": list(required_send_sides(outreach)),
            "coverageStatus": "already_sent" if already_sent else "pending",
            "checkedAt": (previous.get("pdfSentAt") or previous.get("greetingSentAt")) if already_sent else None,
            "error": None,
        })
    candidates.sort(key=lambda item: (-float(item["score"]), item["job_id"]))
    return candidates, threshold


def counts(items: list[dict[str, Any]], key: str = "coverageStatus") -> dict[str, int]:
    result: dict[str, int] = {}
    for item in items:
        status = str(item.get(key) or "missing")
        result[status] = result.get(status, 0) + 1
    return dict(sorted(result.items()))


def save_ledger(path: Path, payload: dict[str, Any]) -> None:
    payload["updatedAt"] = now()
    payload["summary"] = counts(payload["items"])
    payload["scanFinished"] = all(item.get("coverageStatus") in TERMINAL_PRECHECK for item in payload["items"])
    payload["complete"] = all(item.get("coverageStatus") in {"already_sent", "contacted_skip", "uncontacted"} for item in payload["items"])
    payload["reconciled"] = sum(payload["summary"].values()) == payload["totalRecommended"]
    write(path, payload)


def precheck(workspace: Path, ledger: Path, minimum: float | None, max_screens: int) -> dict[str, Any]:
    candidates, threshold = build_candidates(workspace, minimum)
    payload: dict[str, Any] = {
        "ok": True, "mode": "read_only_precheck", "createdAt": now(), "updatedAt": now(),
        "minimumScore": threshold, "totalRecommended": len(candidates),
        "requiredLiveChecks": sum(item["coverageStatus"] == "pending" for item in candidates),
        "items": candidates, "summary": {}, "scanFinished": False, "complete": False,
        "reconciled": True, "sendingEnabledByThisCommand": False,
    }
    lock = ledger.with_suffix(".lock")
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(descriptor, str(os.getpid()).encode("ascii"))
        os.close(descriptor)
    except FileExistsError as exc:
        raise RuntimeError(f"覆盖核查已在运行或遗留锁文件：{lock}") from exc
    save_ledger(ledger, payload)
    script = workspace / "plugin/skills/boss-career-assistant/scripts/mobile_outreach.py"
    try:
        for index, item in enumerate(payload["items"], 1):
            if item["coverageStatus"] == "already_sent":
                continue
            item["coverageStatus"] = "checking"
            item["attemptedAt"] = now()
            save_ledger(ledger, payload)
            command = [sys.executable, str(script), "verify", "--workspace", str(workspace),
                       "--job-ref", item["job_id"], "--max-screens", str(max_screens)]
            print(f"PRECHECK {index}/{len(payload['items'])} {item['job_id']} {item['company']} | {item['title']}", flush=True)
            try:
                completed = subprocess.run(command, cwd=workspace, text=True, encoding="utf-8", errors="replace",
                                           capture_output=True, timeout=360)
                log_path = workspace / "boss-career-data/Temp" / f"precheck-{item['job_id']}.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(completed.stdout + completed.stderr, encoding="utf-8")
                if completed.returncode == 0:
                    result = json.loads(completed.stdout)
                    item.update({
                        "chatStatus": result.get("status"), "hr": result.get("hr"), "url": result.get("url"),
                        "chatButton": result.get("chatButton"),
                        "coverageStatus": "contacted_skip" if result.get("status") == "contacted" else
                                          "uncontacted" if result.get("status") == "uncontacted" else "unknown",
                        "checkedAt": now(), "error": None,
                    })
                else:
                    item.update({"coverageStatus": "verify_failed", "checkedAt": now(),
                                 "error": (completed.stdout + completed.stderr).strip()[-2000:]})
            except Exception as exc:
                item.update({"coverageStatus": "verify_failed", "checkedAt": now(), "error": str(exc)})
            save_ledger(ledger, payload)
    finally:
        lock.unlink(missing_ok=True)
    return payload


def filter_resume_input(workspace: Path, ledger_path: Path, source: Path, output: Path) -> dict[str, Any]:
    ledger = load(ledger_path, {})
    if not ledger.get("scanFinished") or not ledger.get("reconciled"):
        raise RuntimeError("全量核查尚未结束或总数未对账，禁止生成过滤输入")
    allowed = {item["job_id"] for item in ledger.get("items", []) if item.get("coverageStatus") == "uncontacted"}
    items = load(source, [])
    selected = [item for item in items if str((item.get("job") or {}).get("job_id")) in allowed]
    omitted = [{
        "job_id": str((item.get("job") or {}).get("job_id")),
        "reason": next((entry.get("coverageStatus") for entry in ledger.get("items", [])
                        if entry.get("job_id") == str((item.get("job") or {}).get("job_id"))), "not_in_ledger"),
    } for item in items if item not in selected]
    write(output, selected)
    report = {"ok": True, "sourceCount": len(items), "selectedCount": len(selected),
              "omitted": omitted, "output": str(output), "containsOnlyUncontacted": True}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def manifest_entries(workspace: Path) -> dict[str, dict[str, Any]]:
    manifest = load(workspace / "boss-career-data/resume-generation-manifest.mobile_app.json", {})
    return {str(item.get("job_id")): item for item in manifest.get("generated", []) if item.get("job_id")}


def audit(workspace: Path, ledger_path: Path, output: Path | None) -> dict[str, Any]:
    ledger = load(ledger_path, {})
    if not ledger.get("scanFinished") or not ledger.get("reconciled"):
        raise RuntimeError("必须先完成全量只读核查并通过对账")
    results = load(workspace / "boss-career-data/outreach-results.json", {"jobs": {}}).get("jobs", {})
    profile = load(workspace / "boss-career-data/profile.json", {})
    outreach = profile.get("outreach") or {}
    manifests = manifest_entries(workspace)
    audited = []
    for original in ledger.get("items", []):
        item = dict(original)
        job_id = item["job_id"]
        previous = results.get(job_id) or {}
        png_sent = bool(previous.get("pngSent"))
        greeting_sent = bool(previous.get("greetingSent"))
        pdf_sent = bool(previous.get("pdfSent"))
        entry = manifests.get(job_id) or {}
        validation = entry.get("validation") or {}
        gates = {name: bool(validation.get(name)) for name in ("htmlStaticPassed", "docxGatePassed", "pdfInspectPassed", "visualReviewed")}
        artifacts = {name: bool(entry.get(name) and Path(entry[name]).is_file()) for name in ARTIFACTS}
        item.update({"pngSent": png_sent, "greetingSent": greeting_sent, "pdfSent": pdf_sent,
                     "pdfRequestPendingConfirmation": previous.get("pdfRequestPendingConfirmation") is True,
                     "requiredComponents": list(required_send_sides(outreach)), "validation": gates, "artifacts": artifacts})
        if item.get("coverageStatus") == "already_sent":
            final = "preexisting_sent"
        elif send_sides_complete(previous, outreach):
            final = "complete_success"
        elif png_sent or greeting_sent or pdf_sent:
            final = "partial_success"
        elif item.get("coverageStatus") == "contacted_skip":
            final = "contacted_skip"
        elif item.get("coverageStatus") in {"unknown", "verify_failed"}:
            final = item["coverageStatus"]
        elif item.get("coverageStatus") != "uncontacted":
            final = "not_fully_checked"
        elif all(artifacts.values()) and all(gates.values()):
            final = "ready_to_send"
        elif any(artifacts.values()):
            final = "validation_incomplete"
        else:
            final = "needs_resume"
        item["finalStatus"] = final
        audited.append(item)
    summary = counts(audited, "finalStatus")
    report = {
        "ok": True, "mode": "delivery_coverage_audit", "createdAt": now(),
        "totalRecommended": len(audited), "summary": summary,
        "reconciled": sum(summary.values()) == len(audited), "items": audited,
        "allLiveChecked": all(item.get("coverageStatus") in TERMINAL_PRECHECK for item in audited),
        "noUnreviewedReadyJobs": not any(item["finalStatus"] == "ready_to_send" for item in audited),
        "autonomousSending": False,
    }
    if output:
        write(output, report)
    print(json.dumps({key: value for key, value in report.items() if key != "items"}, ensure_ascii=False, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("precheck", "filter-resume-input", "audit"))
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--ledger", help="覆盖台账路径；默认 boss-career-data/outreach-coverage.json")
    parser.add_argument("--minimum-score", type=float)
    parser.add_argument("--max-screens", type=int, default=12)
    parser.add_argument("--source", help="filter-resume-input 的完整岗位输入 JSON")
    parser.add_argument("--output", help="过滤输入或最终审计报告路径")
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    ledger = Path(args.ledger).resolve() if args.ledger else workspace / "boss-career-data/outreach-coverage.json"
    if args.command == "precheck":
        result = precheck(workspace, ledger, args.minimum_score, args.max_screens)
        print(json.dumps({key: value for key, value in result.items() if key != "items"}, ensure_ascii=False, indent=2))
    elif args.command == "filter-resume-input":
        if not args.source or not args.output:
            parser.error("filter-resume-input 需要 --source 和 --output")
        filter_resume_input(workspace, ledger, Path(args.source).resolve(), Path(args.output).resolve())
    else:
        audit(workspace, ledger, Path(args.output).resolve() if args.output else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
