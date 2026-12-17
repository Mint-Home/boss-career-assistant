#!/usr/bin/env python3
"""Reusable local gates for the BOSS daily dual-channel workflow."""
from __future__ import annotations

import argparse
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit, urlunsplit

EXCLUSIONS_SPEC = importlib.util.spec_from_file_location("recommendation_exclusions", Path(__file__).resolve().with_name("recommendation_exclusions.py"))
EXCLUSIONS = importlib.util.module_from_spec(EXCLUSIONS_SPEC)
EXCLUSIONS_SPEC.loader.exec_module(EXCLUSIONS)

CHANNELS = ("pc_web", "mobile_app")
JOB_FIELDS = (
    "title", "company", "hr_name", "description", "location", "salary",
    "experience", "education", "url", "status_evidence", "expected_job",
    "communication_status",
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def root(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / "boss-career-data"


def recommendation_path(data: Path, channel: str) -> Path:
    return data / "recommendations.json" if channel == "mobile_app" else data / "pc-channel" / "recommendations-current.json"


def job_maps(data: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    sources = [
        data / "discovery-runs" / "2026-11-23" / "jobs.json",
        data / "jobs.json",
        data / "pc-channel" / "jobs-current.json",
    ]
    for source in sources:
        for job in load(source, []) or []:
            if isinstance(job, dict) and job.get("job_id"):
                result[str(job["job_id"])] = job
    return result


def daily_resume_queue(workspace: Path) -> dict[str, Any]:
    data = root(workspace)
    profile = load(data / "profile.json", {}) or {}
    archive = load(data / "recommendation-archive.json", {"jobs": []})
    stages = {str(item.get("job_id")): str(item.get("stage") or "未推进") for item in archive.get("jobs", [])}
    jobs = job_maps(data)
    queue: list[dict[str, Any]] = []
    for channel in CHANNELS:
        for rec in load(recommendation_path(data, channel), []) or []:
            job_id = str(rec.get("job_id") or "").strip()
            recommendation_excluded = EXCLUSIONS.is_excluded(profile, job_id) or rec.get("recommendation_excluded") is True
            if not recommendation_excluded and (not rec.get("recommended") or not rec.get("eligible") or rec.get("semantic_status") != "complete"):
                continue
            job = dict(jobs.get(job_id) or {})
            job.update({key: rec.get(key) for key in ("job_id", "title", "company", "url", "location") if rec.get(key) is not None})
            stage = stages.get(job_id, "未推进")
            entry = {
                "job_id": job_id, "channel": channel, "title": job.get("title"),
                "company": job.get("company"), "score": rec.get("score"), "stage": stage,
                "url": job.get("url"), "status": "ready", "reason": "过线且档案阶段为未推进",
            }
            if not job_id:
                entry.update(status="invalid", reason="真实 job_id 缺失")
            elif recommendation_excluded:
                entry.update(status=EXCLUSIONS.EXCLUDED_STATUS, reason=EXCLUSIONS.EXCLUDED_REASON)
            elif stage != "未推进":
                entry.update(status="excluded_stage", reason=f"当前阶段为{stage}，不重复生成")
            elif not str(job.get("description") or "").strip():
                entry.update(status="needs_job_detail", reason="完整 JD 缺失")
            queue.append(entry)
    ready = [item for item in queue if item["status"] == "ready"]
    result = {
        "ok": True, "generatedAt": now_iso(), "queueCount": len(ready),
        "byChannel": {channel: sum(item["channel"] == channel for item in ready) for channel in CHANNELS},
        "excludedStageCount": sum(item["status"] == "excluded_stage" for item in queue),
        "excludedRecommendationCount": sum(item["status"] == EXCLUSIONS.EXCLUDED_STATUS for item in queue),
        "needsJobDetailCount": sum(item["status"] == "needs_job_detail" for item in queue),
        "items": ready, "excluded": [item for item in queue if item["status"] != "ready"],
        "rule": "仅当前推荐、未移出推荐池、eligible、语义完整、达到分数线且持久档案为未推进的岗位进入队列；Profile 排除状态优先于旧推荐文件",
    }
    save(data / "daily-resume-queue.json", result)
    return result


def prepare_mobile_import(workspace: Path) -> dict[str, Any]:
    data = root(workspace)
    source = data / "mobile-channel" / "detailed-jobs.json"
    records = load(source, []) or []
    ready: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for item in records:
        job = dict(item)
        job["title"] = re.sub(r"\s*(?:@%|&@|@&|%%)\s*$", "", str(job.get("title") or "")).strip()
        if "可Base长沙/深圳" in str(job.get("description") or ""):
            job["location"] = f"{job.get('location') or '长沙·望城区'}；JD 注明可 Base 长沙／深圳"
        job.pop("list_evidence", None)
        if not job.get("job_id") or not job.get("description") or "查看更多" in str(job.get("description")):
            errors.append({"title": job.get("title"), "error": "真实 ID 或完整 JD 缺失"})
            continue
        ready.append(job)
    merged: dict[str, dict[str, Any]] = {}
    for job in ready:
        job_id = str(job["job_id"])
        merged[job_id] = merge_job(merged[job_id], job, "mobile_app") if job_id in merged else job
    records = list(merged.values())
    target = data / "mobile-channel" / "import-ready.json"
    save(target, records)
    return {
        "ok": not errors, "input": str(source), "output": str(target),
        "records": len(records), "sourceRecords": len(ready),
        "uniqueJobIds": len(merged), "errors": errors,
    }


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


def normalize_pc_job(raw: dict[str, Any], imported_at: str) -> dict[str, Any]:
    title = str(raw.get("title") or "").strip()
    description = str(raw.get("description") or "").strip()
    if not title or not description or raw.get("truncated"):
        raise ValueError("PC 岗位缺少完整 JD")
    url = canonical_url(raw.get("url"))
    job_id = str(raw.get("job_id") or "").strip() or url
    if not job_id:
        raise ValueError("PC 岗位缺少真实 job_id 或规范化 URL")
    source = str(raw.get("source") or "boss_pc_web").strip()
    query = raw.get("query")
    job = {
        "job_id": job_id, "title": title, "description": description,
        "channel": "pc_web", "channels": ["pc_web"], "source": source, "sources": [source],
        "query": query, "queries": string_list(raw.get("queries") or query or raw.get("expected_job") or source),
        "collected": raw.get("collected") if isinstance(raw.get("collected"), bool) else None,
        "applied": raw.get("applied") if isinstance(raw.get("applied"), bool) else None,
        "pc_captured_at": raw.get("captured_at") or imported_at,
    }
    for field in JOB_FIELDS:
        if field in raw:
            job[field] = raw[field]
    if url:
        job["url"] = url
    return job


def merge_job(existing: dict[str, Any], incoming: dict[str, Any], channel: str) -> dict[str, Any]:
    merged = dict(existing)
    for field in JOB_FIELDS:
        value = incoming.get(field)
        if value is not None and (value != "" or not merged.get(field)):
            merged[field] = value
    for field in ("collected", "applied"):
        if incoming.get(field) is not None:
            merged[field] = incoming[field]
    merged["channels"] = string_list(existing.get("channels") or existing.get("channel") or channel)
    merged["channels"] = string_list(merged["channels"] + [channel])
    merged["sources"] = string_list(existing.get("sources") or existing.get("source") or channel)
    merged["sources"] = string_list(merged["sources"] + string_list(incoming.get("sources") or incoming.get("source") or []))
    merged["queries"] = string_list(existing.get("queries") or existing.get("query") or existing.get("source"))
    merged["queries"] = string_list(merged["queries"] + string_list(incoming.get("queries") or incoming.get("query") or incoming.get("expected_job") or []))
    merged["channel"] = merged["channels"][0]
    merged["source"] = merged["sources"][0]
    merged[f"{channel}_captured_at"] = incoming.get(f"{channel}_captured_at")
    return merged


def import_pc_jobs(workspace: Path, input_path: Path) -> dict[str, Any]:
    data = root(workspace)
    imported_at = now_iso()
    payload = load(input_path.expanduser().resolve())
    records = payload.get("jobs") if isinstance(payload, dict) else payload
    if not isinstance(records, list):
        raise ValueError("PC 岗位输入必须是数组或包含 jobs 数组的对象")
    normalized: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            errors.append({"index": index, "error": "岗位记录必须是对象"})
            continue
        try:
            normalized.append(normalize_pc_job(raw, imported_at))
        except ValueError as exc:
            errors.append({"index": index, "title": raw.get("title"), "error": str(exc)})
    if errors:
        return {"ok": False, "errors": errors, "validCount": len(normalized)}
    current_path = data / "pc-channel" / "jobs-current.json"
    current = {str(item.get("job_id")): item for item in load(current_path, []) or [] if item.get("job_id")}
    global_jobs = {str(item.get("job_id")): item for item in load(data / "jobs.json", []) or [] if item.get("job_id")}
    added = 0
    updated = 0
    for job in normalized:
        job_id = str(job["job_id"])
        if job_id in current:
            current[job_id] = merge_job(current[job_id], job, "pc_web")
            updated += 1
        else:
            current[job_id] = job
            added += 1
        global_jobs[job_id] = merge_job(global_jobs[job_id], job, "pc_web") if job_id in global_jobs else job
    save(current_path, list(current.values()))
    save(data / "jobs.json", list(global_jobs.values()))
    result = {
        "ok": True, "channel": "pc_web", "input": str(input_path), "output": str(current_path),
        "receivedCount": len(records), "addedCount": added, "updatedCount": updated,
        "currentJobCount": len(current), "mergedJobCount": len(global_jobs), "importedAt": imported_at,
    }
    save(data / "pc-channel" / "last-import.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("resume-queue", "prepare-mobile", "import-pc", "cleanup-snapshots"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--input", type=Path)
    parser.add_argument("--retention-days", type=int)
    parser.add_argument("--apply", action="store_true", help="实际删除过期快照；默认仅预览")
    args = parser.parse_args()
    try:
        if args.command == "resume-queue":
            result = daily_resume_queue(args.workspace)
        elif args.command == "prepare-mobile":
            result = prepare_mobile_import(args.workspace)
        elif args.command == "cleanup-snapshots":
            import snapshot_maintenance
            result = snapshot_maintenance.cleanup_snapshots(
                args.workspace, retention_days=args.retention_days, apply=args.apply,
            )
        else:
            if not args.input:
                raise ValueError("import-pc 需要 --input")
            result = import_pc_jobs(args.workspace, args.input)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
