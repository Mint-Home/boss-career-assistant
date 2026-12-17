#!/usr/bin/env python3
"""Persistent, reversible recommendation exclusions and immediate queue invalidation."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PROFILE_FIELD = "recommendation_exclusions"
EXCLUDED_STATUS = "excluded_recommendation"
EXCLUDED_REASON = "已移出推荐池，终止后续简历与沟通；历史档案和已有文件保留"
HISTORICAL_OUTREACH_STATUSES = {"already_sent", "already_contacted"}


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def exclusion_records(profile: dict[str, Any]) -> list[dict[str, Any]]:
    records = profile.get(PROFILE_FIELD, [])
    if not isinstance(records, list):
        raise ValueError(f"{PROFILE_FIELD} 必须是数组")
    return [item for item in records if isinstance(item, dict) and str(item.get("job_id") or "").strip()]


def excluded_job_ids(profile: dict[str, Any]) -> set[str]:
    return {str(item["job_id"]).strip() for item in exclusion_records(profile)}


def exclusion_for(profile: dict[str, Any], job_id: Any) -> dict[str, Any] | None:
    identity = str(job_id or "").strip()
    if not identity:
        return None
    return next((item for item in exclusion_records(profile) if str(item.get("job_id")).strip() == identity), None)


def is_excluded(profile: dict[str, Any], job_id: Any) -> bool:
    return exclusion_for(profile, job_id) is not None


def set_exclusion(
    profile: dict[str, Any],
    job: dict[str, Any],
    excluded: bool,
    excluded_at: str,
    reason: str = "用户在看板手动移出推荐池",
) -> tuple[dict[str, Any], str]:
    """Modify the supplied profile; the caller owns validation and atomic persistence."""
    job_id = str(job.get("job_id") or "").strip()
    if not job_id:
        raise ValueError("移出或恢复推荐必须提供真实 job_id")
    records = exclusion_records(profile)
    existing = next((item for item in records if str(item.get("job_id")).strip() == job_id), None)
    if excluded:
        if existing is not None:
            return existing, "exists"
        entry = {
            "job_id": job_id,
            "title": str(job.get("title") or job.get("job_title") or "").strip(),
            "company": str(job.get("company") or "").strip(),
            "excluded_at": excluded_at,
            "reason": str(reason or "用户在看板手动移出推荐池").strip(),
        }
        profile[PROFILE_FIELD] = records + [entry]
        return entry, "excluded"
    if existing is None:
        return {"job_id": job_id, "title": str(job.get("title") or "")}, "missing"
    profile[PROFILE_FIELD] = [item for item in records if str(item.get("job_id")).strip() != job_id]
    return existing, "restored"


def _invalidate_daily_queue(data: Path, job_id: str, job: dict[str, Any], excluded_at: str) -> int:
    path = data / "daily-resume-queue.json"
    payload = load_json(path)
    if payload is None:
        return 0
    if not isinstance(payload, dict):
        raise ValueError("daily-resume-queue.json 必须是对象")
    items = payload.get("items", [])
    excluded = payload.get("excluded", [])
    if not isinstance(items, list) or not isinstance(excluded, list):
        raise ValueError("daily-resume-queue.json 的 items/excluded 必须是数组")
    invalidated = [item for item in items if isinstance(item, dict) and str(item.get("job_id") or "") == job_id]
    retained = [item for item in items if not (isinstance(item, dict) and str(item.get("job_id") or "") == job_id)]
    entry = {
        **(invalidated[-1] if invalidated else {}),
        "job_id": job_id,
        "title": job.get("title") or (invalidated[-1].get("title") if invalidated else ""),
        "company": job.get("company") or (invalidated[-1].get("company") if invalidated else ""),
        "status": EXCLUDED_STATUS,
        "reason": EXCLUDED_REASON,
        "excludedAt": excluded_at,
    }
    excluded = [item for item in excluded if not (isinstance(item, dict) and str(item.get("job_id") or "") == job_id)]
    excluded.append(entry)
    channels = list(dict.fromkeys(["pc_web", "mobile_app"] + [str(item.get("channel")) for item in retained if isinstance(item, dict) and item.get("channel")]))
    payload.update({
        "items": retained,
        "excluded": excluded,
        "queueCount": len(retained),
        "byChannel": {channel: sum(isinstance(item, dict) and item.get("channel") == channel for item in retained) for channel in channels},
        "excludedStageCount": sum(isinstance(item, dict) and item.get("status") == "excluded_stage" for item in excluded),
        "excludedRecommendationCount": sum(isinstance(item, dict) and item.get("status") == EXCLUDED_STATUS for item in excluded),
        "needsJobDetailCount": sum(isinstance(item, dict) and item.get("status") == "needs_job_detail" for item in excluded),
        "lastRecommendationExclusionAt": excluded_at,
    })
    save_json(path, payload)
    return len(invalidated)


def _invalidate_preferred_queue(data: Path, job_id: str, excluded_at: str) -> int:
    path = data / "preferred-resume-queue.json"
    payload = load_json(path)
    if payload is None:
        return 0
    if not isinstance(payload, dict) or not isinstance(payload.get("queue", []), list):
        raise ValueError("preferred-resume-queue.json 结构无效")
    changed = 0
    queue = payload.get("queue", [])
    for item in queue:
        if isinstance(item, dict) and str(item.get("job_id") or "") == job_id:
            item.update(status=EXCLUDED_STATUS, next_action=EXCLUDED_REASON, excludedAt=excluded_at)
            changed += 1
    payload.update({
        "readyCount": sum(isinstance(item, dict) and item.get("status") == "ready" for item in queue),
        "alreadyGeneratedCount": sum(isinstance(item, dict) and item.get("status") == "already_generated" for item in queue),
        "needsJobDetailCount": sum(isinstance(item, dict) and item.get("status") == "needs_job_detail" for item in queue),
        "needsResumeLibraryCount": sum(isinstance(item, dict) and item.get("status") == "needs_resume_library" for item in queue),
        "excludedRecommendationCount": sum(isinstance(item, dict) and item.get("status") == EXCLUDED_STATUS for item in queue),
        "lastRecommendationExclusionAt": excluded_at,
    })
    save_json(path, payload)
    return changed


def _invalidate_outreach_queue(data: Path, job_id: str, excluded_at: str) -> int:
    path = data / "outreach-queue.json"
    payload = load_json(path)
    if payload is None:
        return 0
    if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
        raise ValueError("outreach-queue.json 结构无效")
    changed = 0
    items = payload.get("items", [])
    for item in items:
        if not isinstance(item, dict) or str(item.get("job_id") or "") != job_id:
            continue
        if item.get("status") in HISTORICAL_OUTREACH_STATUSES:
            item["recommendationExcluded"] = True
            item["recommendationExclusionNote"] = "已移出推荐池；保留既有沟通／发送证据，不执行新动作"
            continue
        item.update(status="excluded", reason=EXCLUDED_REASON, recommendationExcluded=True, excludedAt=excluded_at)
        item.pop("authorization", None)
        changed += 1
    statuses = ("ready", "needs_resume", "already_contacted", "already_sent", "unknown", "excluded")
    payload["counts"] = {status: sum(isinstance(item, dict) and item.get("status") == status for item in items) for status in statuses}
    payload["lastRecommendationExclusionAt"] = excluded_at
    save_json(path, payload)
    return changed


def invalidate_pending_queues(data: Path, job_id: str, job: dict[str, Any], excluded_at: str) -> dict[str, int]:
    """Fail closed for existing files; completed send/contact evidence is never rewritten."""
    identity = str(job_id or "").strip()
    if not identity:
        raise ValueError("旧队列失效必须提供真实 job_id")
    return {
        "dailyResume": _invalidate_daily_queue(data, identity, job, excluded_at),
        "preferredResume": _invalidate_preferred_queue(data, identity, excluded_at),
        "outreach": _invalidate_outreach_queue(data, identity, excluded_at),
    }
