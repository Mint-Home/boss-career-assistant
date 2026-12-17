#!/usr/bin/env python3
"""手机 BOSS 发现流程的分来源运行台账；只写工作区私有数据目录。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

from assistant_data import data_root, discovery_plan, load_json, save_json

RUN_STATE_NAME = "run-state.json"
SOURCE_STATUSES = {"pending", "in_progress", "completed", "blocked", "skipped", "failed"}
SUCCESS_STATUSES = {"completed", "skipped"}
COUNT_FIELDS = ("visibleCount", "expandedCount", "shortlistedCount", "importedCount")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def run_state_path(workspace: Path) -> Path:
    return data_root(workspace) / "mobile-channel" / RUN_STATE_NAME


def new_source(
    source_key: str,
    source_type: str,
    query: str | None = None,
    expected_job: str | None = None,
) -> dict[str, Any]:
    return {
        "sourceKey": source_key,
        "sourceType": source_type,
        "query": query,
        "expectedJob": expected_job,
        "keywordless": query is None,
        "status": "pending",
        **{field: 0 for field in COUNT_FIELDS},
        "importedJobIds": [],
        "error": None,
        "note": None,
        "evidence": None,
        "updatedAt": now_iso(),
        "history": [],
    }


def summarize_run(run: dict[str, Any]) -> dict[str, Any]:
    sources = run.get("sources") if isinstance(run.get("sources"), list) else []
    statusCounts = {status: 0 for status in sorted(SOURCE_STATUSES)}
    for source in sources:
        status = str(source.get("status") or "pending")
        statusCounts[status] = statusCounts.get(status, 0) + 1
    total = len(sources)
    successful = sum(statusCounts.get(status, 0) for status in SUCCESS_STATUSES)
    imported = sum(int(source.get("importedCount") or 0) for source in sources)
    expanded = sum(int(source.get("expandedCount") or 0) for source in sources)
    if not total:
        overall = "not_started"
    elif successful == total:
        overall = "completed"
    elif statusCounts.get("completed", 0) or imported or expanded:
        overall = "partial"
    elif statusCounts.get("failed", 0):
        overall = "failed"
    elif statusCounts.get("blocked", 0):
        overall = "blocked"
    else:
        overall = "in_progress"
    next_sources = [
        str(source.get("sourceKey"))
        for source in sources
        if source.get("status") not in SUCCESS_STATUSES
    ]
    return {
        "runId": run.get("runId"),
        "overallStatus": overall,
        "isPartial": overall == "partial",
        "sourceCount": total,
        "completedSourceCount": statusCounts.get("completed", 0),
        "skippedSourceCount": statusCounts.get("skipped", 0),
        "successfulSourceCount": successful,
        "statusCounts": statusCounts,
        "visibleCount": sum(int(source.get("visibleCount") or 0) for source in sources),
        "expandedCount": expanded,
        "shortlistedCount": sum(int(source.get("shortlistedCount") or 0) for source in sources),
        "importedCount": imported,
        "nextSources": next_sources,
        "updatedAt": run.get("updatedAt"),
    }


def current_run_summary(workspace: Path) -> dict[str, Any]:
    path = run_state_path(workspace)
    if not path.exists():
        return summarize_run({})
    return summarize_run(load_json(path, {}))


def sync_config(workspace: Path, run: dict[str, Any]) -> None:
    path = data_root(workspace) / "mobile-channel.json"
    config = load_json(path, {})
    summary = summarize_run(run)
    config.update({
        "lastRunId": run.get("runId"),
        "lastRunStatus": summary["overallStatus"],
        "lastRunUpdatedAt": run.get("updatedAt"),
        "lastRunSummary": summary,
    })
    save_json(path, config)


def save_run(workspace: Path, run: dict[str, Any]) -> dict[str, Any]:
    run["updatedAt"] = now_iso()
    run["summary"] = summarize_run(run)
    save_json(run_state_path(workspace), run)
    sync_config(workspace, run)
    return run["summary"]


def start_run(workspace: Path, resume: bool = False) -> dict[str, Any]:
    path = run_state_path(workspace)
    if resume and path.exists():
        run = load_json(path, {})
        summary = save_run(workspace, run)
        return {"run": run, "summary": summary, "resumed": True}

    if path.exists():
        previous = load_json(path, {})
        history = path.parent / "run-history" / f"{previous.get('runId') or 'previous'}.json"
        save_json(history, previous)

    plan = discovery_plan(workspace)
    sources = [new_source("recommended_feed", "boss_mobile_recommendations")]
    seen = {"recommended_feed"}
    for item in plan.get("searches", []):
        query = str(item.get("query") or "").strip()
        if query:
            key = f"keyword:{query}"
            source = new_source(key, "boss_mobile_search", query=query)
        else:
            key = "expected_jobs"
            source = new_source(key, "boss_expected_job_recommendations")
            source["note"] = "读取账号全部期望岗位后，按 expected:<实际期望岗位> 分来源记录，再完成本聚合项。"
        if key not in seen:
            sources.append(source)
            seen.add(key)
    run = {
        "schemaVersion": 1,
        "runId": datetime.now().strftime("mobile-%Y%m%d-%H%M%S-%f"),
        "channel": "mobile_app",
        "readOnly": True,
        "startedAt": now_iso(),
        "sources": sources,
    }
    summary = save_run(workspace, run)
    return {"run": run, "summary": summary, "resumed": False}


def update_source(
    workspace: Path,
    source_key: str,
    status: str,
    *,
    source_type: str | None = None,
    query: str | None = None,
    expected_job: str | None = None,
    counts: dict[str, int] | None = None,
    error: str | None = None,
    note: str | None = None,
    evidence: str | None = None,
) -> dict[str, Any]:
    if status not in SOURCE_STATUSES:
        raise ValueError(f"不支持来源状态：{status}")
    if status == "skipped" and not (error or note):
        raise ValueError("skipped 必须记录原因")
    path = run_state_path(workspace)
    if not path.exists():
        raise ValueError("尚未开始手机运行，请先执行 start")
    run = load_json(path, {})
    sources = run.setdefault("sources", [])
    source = next((item for item in sources if item.get("sourceKey") == source_key), None)
    if source is None:
        source = new_source(source_key, source_type or "boss_mobile_app", query, expected_job)
        sources.append(source)
    previous = source.get("status", "pending")
    source["status"] = status
    if source_type:
        source["sourceType"] = source_type
    if query is not None:
        source["query"] = query
        source["keywordless"] = False
    if expected_job is not None:
        source["expectedJob"] = expected_job
        source["keywordless"] = True
    for field, value in (counts or {}).items():
        if field not in COUNT_FIELDS:
            raise ValueError(f"不支持计数字段：{field}")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{field} 必须是非负整数")
        source[field] = value
    if error is not None:
        source["error"] = error[:1000]
    if note is not None:
        source["note"] = note[:1000]
    if evidence is not None:
        source["evidence"] = evidence[:1000]
    source["updatedAt"] = now_iso()
    source.setdefault("history", []).append({
        "at": source["updatedAt"],
        "from": previous,
        "to": status,
        "error": source.get("error"),
        "note": source.get("note"),
        "evidence": source.get("evidence"),
    })
    summary = save_run(workspace, run)
    return {"source": source, "summary": summary, "runId": run.get("runId")}


def record_imported_jobs(workspace: Path, jobs: list[dict[str, Any]]) -> dict[str, Any]:
    path = run_state_path(workspace)
    if not path.exists():
        return current_run_summary(workspace)
    run = load_json(path, {})
    sources = run.setdefault("sources", [])
    changed = False
    for job in jobs:
        query = str(job.get("query") or "").strip()
        expected_job = str(job.get("expected_job") or "").strip()
        source_name = str(job.get("source") or "").strip()
        if query:
            key = f"keyword:{query}"
            source_type = "boss_mobile_search"
        elif expected_job:
            key = f"expected:{expected_job}"
            source_type = "boss_expected_job_recommendations"
        elif source_name == "boss_mobile_recommendations":
            key = "recommended_feed"
            source_type = source_name
        else:
            continue
        source = next((item for item in sources if item.get("sourceKey") == key), None)
        if source is None:
            source = new_source(key, source_type, query or None, expected_job or None)
            sources.append(source)
        identity = str(job.get("job_id") or "").strip()
        imported_ids = source.setdefault("importedJobIds", [])
        if identity and identity not in imported_ids:
            imported_ids.append(identity)
            changed = True
        source["importedCount"] = len(imported_ids)
        if source.get("status") == "pending":
            source["status"] = "in_progress"
        source["updatedAt"] = now_iso()
    if changed:
        save_run(workspace, run)
    return current_run_summary(workspace)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("start", "status", "update"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--source-key")
    parser.add_argument("--source-type")
    parser.add_argument("--status", choices=sorted(SOURCE_STATUSES))
    parser.add_argument("--query")
    parser.add_argument("--expected-job")
    parser.add_argument("--visible-count", type=int)
    parser.add_argument("--expanded-count", type=int)
    parser.add_argument("--shortlisted-count", type=int)
    parser.add_argument("--imported-count", type=int)
    parser.add_argument("--error")
    parser.add_argument("--note")
    parser.add_argument("--evidence")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "start":
            result = start_run(args.workspace, args.resume)
            output = {
                "ok": True,
                "runId": result["run"].get("runId"),
                "resumed": result["resumed"],
                "summary": result["summary"],
            }
        elif args.command == "status":
            output = {"ok": True, "summary": current_run_summary(args.workspace)}
        else:
            if not args.source_key or not args.status:
                raise ValueError("update 需要 --source-key 和 --status")
            counts = {
                field: value
                for field, value in {
                    "visibleCount": args.visible_count,
                    "expandedCount": args.expanded_count,
                    "shortlistedCount": args.shortlisted_count,
                    "importedCount": args.imported_count,
                }.items()
                if value is not None
            }
            result = update_source(
                args.workspace,
                args.source_key,
                args.status,
                source_type=args.source_type,
                query=args.query,
                expected_job=args.expected_job,
                counts=counts,
                error=args.error,
                note=args.note,
                evidence=args.evidence,
            )
            output = {"ok": True, **result}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
