#!/usr/bin/env python3
"""稳定、可恢复的本地岗位编号；真实 job_id 仍是唯一身份主键。"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable

NUMBER_PATTERN = re.compile(r"J(\d{6,})$", re.IGNORECASE)
REGISTRY_NAME = "job-registry.json"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def data_root(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / "boss-career-data"


def read_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def valid_job_id(value: Any) -> str:
    job_id = str(value or "").strip()
    if not job_id or job_id.casefold() in {"none", "null", "unknown", "undefined"}:
        raise ValueError("岗位编号必须绑定非空的真实 job_id")
    return job_id


def load_registry(workspace: Path) -> dict[str, Any]:
    registry = read_json(data_root(workspace) / REGISTRY_NAME, {"version": 1, "nextNumber": 1, "jobs": {}})
    if not isinstance(registry, dict) or not isinstance(registry.get("jobs"), dict):
        raise ValueError("job-registry.json 格式无效")
    used: dict[str, str] = {}
    for job_id, entry in registry["jobs"].items():
        valid_job_id(job_id)
        if not isinstance(entry, dict) or not NUMBER_PATTERN.fullmatch(str(entry.get("job_number") or "")):
            raise ValueError(f"岗位 {job_id} 的本地编号无效")
        number = str(entry["job_number"]).upper()
        if number in used and used[number] != job_id:
            raise ValueError(f"本地岗位编号重复：{number}")
        used[number] = job_id
        entry["job_number"] = number
    return registry


def register_jobs(workspace: Path, jobs: Iterable[dict[str, Any]]) -> dict[str, str]:
    """按首次出现顺序编号；重复同步、岗位缺席和排序变化均不改变编号。"""
    root = data_root(workspace)
    registry = load_registry(workspace)
    entries = registry["jobs"]
    existing_numbers = [int(NUMBER_PATTERN.fullmatch(entry["job_number"]).group(1)) for entry in entries.values()]
    next_number = max([int(registry.get("nextNumber") or 1), *existing_numbers], default=1)
    changed = False
    timestamp = now_iso()
    seen: set[str] = set()
    for job in jobs:
        if not isinstance(job, dict):
            continue
        try:
            job_id = valid_job_id(job.get("job_id"))
        except ValueError:
            # 历史无身份记录继续保留在 jobs.json，但不伪造编号。
            continue
        if job_id in seen:
            continue
        seen.add(job_id)
        entry = entries.get(job_id)
        if entry is None:
            while f"J{next_number:06d}" in {item["job_number"] for item in entries.values()}:
                next_number += 1
            entry = {"job_number": f"J{next_number:06d}", "createdAt": timestamp}
            next_number += 1
            entries[job_id] = entry
            changed = True
        for field in ("title", "company", "url"):
            value = job.get(field)
            if value not in (None, "") and entry.get(field) != value:
                entry[field] = value
                changed = True
        entry["updatedAt"] = timestamp
    registry["nextNumber"] = next_number
    registry["updatedAt"] = timestamp
    if changed or not (root / REGISTRY_NAME).exists():
        write_json(root / REGISTRY_NAME, registry)

    mapping = {job_id: str(entry["job_number"]) for job_id, entry in entries.items()}
    jobs_path = root / "jobs.json"
    stored_jobs = read_json(jobs_path, None)
    if isinstance(stored_jobs, list):
        jobs_changed = False
        for stored in stored_jobs:
            if not isinstance(stored, dict):
                continue
            job_id = str(stored.get("job_id") or "").strip()
            number = mapping.get(job_id)
            if number and stored.get("job_number") != number:
                stored["job_number"] = number
                jobs_changed = True
        if jobs_changed:
            write_json(jobs_path, stored_jobs)
    return mapping


def register_job_ids(workspace: Path, job_ids: Iterable[str]) -> dict[str, str]:
    root = data_root(workspace)
    stored = read_json(root / "jobs.json", [])
    by_id = {str(job.get("job_id")): job for job in stored if isinstance(job, dict) and job.get("job_id")}
    requested = []
    for value in job_ids:
        job_id = valid_job_id(value)
        requested.append(by_id.get(job_id) or {"job_id": job_id})
    return register_jobs(workspace, requested)


def resolve_job_reference(workspace: Path, reference: str) -> tuple[str, str]:
    """接受真实 job_id 或 J000001；拒绝未知编号，绝不按数组下标猜测。"""
    value = str(reference or "").strip()
    if not value:
        raise ValueError("必须提供真实 job_id 或本地岗位编号")
    registry = load_registry(workspace)
    entries = registry["jobs"]
    if value in entries:
        return value, str(entries[value]["job_number"])
    match = NUMBER_PATTERN.fullmatch(value)
    if match:
        number = f"J{int(match.group(1)):06d}"
        found = next((job_id for job_id, entry in entries.items() if entry["job_number"] == number), None)
        if not found:
            raise ValueError(f"未知本地岗位编号：{value}")
        return found, number
    jobs = read_json(data_root(workspace) / "jobs.json", [])
    if not any(isinstance(job, dict) and str(job.get("job_id")) == value for job in jobs):
        raise ValueError(f"未知真实 job_id：{value}")
    mapping = register_job_ids(workspace, [value])
    return value, mapping[value]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["sync", "resolve"])
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--ref")
    args = parser.parse_args()
    try:
        if args.command == "resolve":
            if not args.ref:
                parser.error("resolve 需要 --ref")
            job_id, number = resolve_job_reference(args.workspace, args.ref)
            result = {"ok": True, "job_id": job_id, "job_number": number}
        else:
            root = data_root(args.workspace)
            jobs = read_json(root / "jobs.json", [])
            archive = read_json(root / "recommendation-archive.json", {"jobs": []})
            mapping = register_jobs(args.workspace, list(jobs) + list(archive.get("jobs", [])))
            result = {"ok": True, "registeredCount": len(mapping), "registry": str(root / REGISTRY_NAME)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
