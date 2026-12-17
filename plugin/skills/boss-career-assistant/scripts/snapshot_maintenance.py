#!/usr/bin/env python3
"""Retention-based cleanup for BOSS mobile UI hierarchy snapshots."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import shutil
from typing import Any, Iterable

DEFAULT_RETENTION_DAYS = 7
MIN_RETENTION_DAYS = 1
MAX_RETENTION_DAYS = 365
PROTECTED_LABEL = re.compile(
    r"fail|failed|error|blocked|blocking|login|captcha|verify|verification|"
    r"失败|异常|验证|登录|受限|中断",
    re.IGNORECASE,
)
CAPTURE_REFERENCE = re.compile(r"captures[\\/]+([^\\/\r\n\"'<>|]+)", re.IGNORECASE)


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


def validate_retention_days(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not float(value).is_integer():
        raise ValueError("snapshot_retention_days 必须是 1–365 的整数天数")
    days = int(value)
    if not MIN_RETENTION_DAYS <= days <= MAX_RETENTION_DAYS:
        raise ValueError("snapshot_retention_days 必须是 1–365 的整数天数")
    return days


def nested_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from nested_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from nested_strings(child)


def protected_snapshot_names(data: Path) -> set[str]:
    """Read current evidence only; historical reports do not pin snapshots forever."""
    mobile = data / "mobile-channel"
    state_files = [
        data / "mobile-channel.json",
        data / "daily-run-report.json",
        mobile / "run-state.json",
        *sorted(mobile.glob("*checkpoint*.json")),
    ]
    protected: set[str] = set()
    for path in state_files:
        if not path.exists():
            continue
        payload = load(path)
        for text in nested_strings(payload):
            for match in CAPTURE_REFERENCE.finditer(text):
                protected.add(match.group(1))
    return protected


def directory_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file() and not child.is_symlink():
            total += child.stat().st_size
    return total


def cleanup_snapshots(
    workspace: Path,
    retention_days: Any = None,
    apply: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    data = workspace.expanduser().resolve() / "boss-career-data"
    profile = load(data / "profile.json", {}) or {}
    days = validate_retention_days(
        retention_days if retention_days is not None else profile.get("snapshot_retention_days", DEFAULT_RETENTION_DAYS)
    )
    moment = now or datetime.now().astimezone()
    cutoff = moment - timedelta(days=days)
    captures = data / "mobile-channel" / "captures"
    protected_names = protected_snapshot_names(data)
    candidates: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total_count = 0
    total_bytes = 0
    recent_count = 0
    protected_count = 0
    skipped_count = 0

    if captures.exists():
        for entry in sorted(captures.iterdir(), key=lambda item: item.name):
            if entry.is_symlink() or not entry.is_dir():
                skipped_count += 1
                continue
            total_count += 1
            try:
                size = directory_size(entry)
                modified = datetime.fromtimestamp(entry.stat().st_mtime, moment.tzinfo)
            except OSError as exc:
                errors.append({"name": entry.name, "error": str(exc)})
                continue
            total_bytes += size
            protected_reason = ""
            if entry.name in protected_names:
                protected_reason = "当前通道、运行状态或断点引用"
            elif PROTECTED_LABEL.search(entry.name):
                protected_reason = "失败、验证或登录异常证据"
            if protected_reason:
                protected_count += 1
                continue
            if modified >= cutoff:
                recent_count += 1
                continue
            candidates.append({
                "path": entry,
                "name": entry.name,
                "bytes": size,
                "modifiedAt": modified.isoformat(timespec="seconds"),
            })

    deleted_count = 0
    deleted_bytes = 0
    if apply:
        for item in candidates:
            path = item["path"]
            try:
                # Only direct, verified snapshot directories below captures reach deletion.
                if path.parent != captures or path.is_symlink() or not path.is_dir():
                    raise OSError("快照路径在清理前发生变化，已跳过")
                shutil.rmtree(path)
                deleted_count += 1
                deleted_bytes += int(item["bytes"])
            except OSError as exc:
                errors.append({"name": item["name"], "error": str(exc)})

    samples = [
        {"name": item["name"], "bytes": item["bytes"], "modifiedAt": item["modifiedAt"]}
        for item in candidates[:50]
    ]
    result = {
        "ok": not errors,
        "status": "preview" if not apply else ("completed" if not errors else "partial"),
        "dryRun": not apply,
        "applied": apply,
        "generatedAt": now_iso(),
        "retentionDays": days,
        "cutoff": cutoff.isoformat(timespec="seconds"),
        "capturesRoot": str(captures),
        "totalSnapshots": total_count,
        "totalBytes": total_bytes,
        "recentCount": recent_count,
        "protectedCount": protected_count,
        "skippedCount": skipped_count,
        "eligibleCount": len(candidates),
        "eligibleBytes": sum(int(item["bytes"]) for item in candidates),
        "deletedCount": deleted_count,
        "deletedBytes": deleted_bytes,
        "candidateSample": samples,
        "candidateSampleTruncated": len(candidates) > len(samples),
        "errors": errors,
        "protection": "保留期限内快照，以及当前通道、运行状态、断点引用和失败／验证／登录异常快照均不删除",
    }
    report = data / "snapshot-cleanup-report.json"
    save(report, result)
    result["reportPath"] = str(report)
    return result
