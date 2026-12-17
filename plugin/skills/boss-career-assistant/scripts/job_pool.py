#!/usr/bin/env python3
"""推荐岗位池的本地只读状态索引；原始 JSON 是唯一事实源，不访问 BOSS。"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any, Iterable

SCHEMA_VERSION = "2"
INDEX_NAME = "job-pool-index.sqlite3"
CHANNELS = ("mobile_app", "pc_web")
SOURCES = {
    "jobs": "jobs.json",
    "registry": "job-registry.json",
    "mobile_recommendations": "recommendations.json",
    "pc_recommendations": "pc-channel/recommendations-current.json",
    "archive": "recommendation-archive.json",
    "chat": "job-chat-status.json",
    "outreach": "outreach-results.json",
    "queue": "outreach-queue.json",
    "profile": "profile.json",
    "mobile_resume": "resume-generation-manifest.mobile_app.json",
    "pc_resume": "resume-generation-manifest.pc_web.json",
}
OUTREACH_STATUSES = (
    "ready", "needs_resume", "unknown", "already_contacted", "already_sent", "partial",
    "partial_png", "partial_greeting", "partial_pdf", "partial_png_pdf",
    "partial_greeting_pdf", "partial_pdf_only", "excluded", "not_queued",
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def data_root(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / "boss-career-data"


def load_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def source_fingerprint(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, relative in SOURCES.items():
        path = root / relative
        try:
            stat = path.stat()
        except FileNotFoundError:
            result[name] = None
        else:
            result[name] = {"mtimeNs": stat.st_mtime_ns, "size": stat.st_size}
    return result


def job_id_of(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    value = str(item.get("job_id") or "").strip()
    return "" if value.casefold() in {"", "none", "null", "unknown", "undefined"} else value


def object_jobs(payload: Any) -> dict[str, dict[str, Any]]:
    jobs = (payload or {}).get("jobs", {}) if isinstance(payload, dict) else {}
    if not isinstance(jobs, dict):
        raise ValueError("岗位状态文件的 jobs 必须是对象")
    return {job_id: item for key, item in jobs.items() if isinstance(item, dict) and (job_id := str(key).strip())}


def list_jobs(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("岗位与推荐快照必须是 JSON 数组")
    return [item for item in payload if isinstance(item, dict)]


def optional_bool(value: Any) -> int | None:
    return int(value) if isinstance(value, bool) else None


def number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def max_number(values: Iterable[Any]) -> float | None:
    valid = [number(value) for value in values]
    valid = [value for value in valid if value is not None]
    return max(valid, default=None)


def excluded_ids(profile: Any) -> set[str]:
    records = (profile or {}).get("recommendation_exclusions", []) if isinstance(profile, dict) else []
    if not isinstance(records, list):
        raise ValueError("profile.recommendation_exclusions 必须是数组")
    return {job_id for item in records if (job_id := job_id_of(item))}


def compact_channel(
    job_id: str,
    channel: str,
    master: dict[str, Any],
    archived: dict[str, Any],
    current: dict[str, Any] | None,
    resume: dict[str, Any],
    excluded: bool,
) -> dict[str, Any]:
    archive_state = dict((archived.get("channel_states") or {}).get(channel) or {})
    current = current or {}
    resume_outputs = (archived.get("resume_outputs") or {}).get(channel) or archive_state.get("resume_outputs") or {}
    manifest = resume.get(job_id) or {}
    validation = manifest.get("validation") or {}
    docx = manifest.get("docx") or resume_outputs.get("docx")
    png = manifest.get("png") or resume_outputs.get("png")
    greeting = manifest.get("greeting") or resume_outputs.get("greeting")
    validated = all(validation.get(key) is True for key in ("docxGatePassed", "pdfInspectPassed", "visualReviewed")) and all((docx, png, greeting))
    generated = bool(docx or png)
    source = current or archive_state
    return {
        "job_id": job_id,
        "channel": channel,
        "in_current": int(bool(current)),
        "recommended": int(not excluded and current.get("recommended") is True) if current else None,
        "eligible": optional_bool(current.get("eligible")) if current else None,
        "score": number(source.get("score")),
        "rule_score": number(source.get("rule_score")),
        "semantic_score": number(source.get("semantic_score")),
        "base_score": number(source.get("base_score")),
        "related_role_bonus": number(source.get("related_role_bonus")),
        "large_company_bonus": number(source.get("large_company_bonus")),
        "gap_penalty": number(source.get("gap_penalty")),
        "semantic_status": source.get("semantic_status"),
        "sources": source.get("sources") or ([source.get("source")] if source.get("source") else []),
        "queries": source.get("queries") or [],
        "archive_recommendation_count": int(archive_state.get("recommendation_count") or 0),
        "last_recommended_at": current.get("last_recommended_at") or archive_state.get("last_recommended_at"),
        "resume_status": "validated" if validated else "generated" if generated else "missing",
        "resume_validated": int(validated),
        "output_dir": manifest.get("output_dir") or resume_outputs.get("output_dir") or archive_state.get("output_dir"),
        "docx": docx,
        "png": png,
        "greeting": greeting,
    }


def build_snapshot(root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    before = source_fingerprint(root)
    masters = list_jobs(load_json(root / SOURCES["jobs"], []))
    registry_payload = load_json(root / SOURCES["registry"], {"jobs": {}})
    registry = object_jobs(registry_payload)
    archive_payload = load_json(root / SOURCES["archive"], {"jobs": []})
    archived_items = list_jobs(archive_payload.get("jobs", [])) if isinstance(archive_payload, dict) else (_ for _ in ()).throw(ValueError("推荐档案必须是对象"))
    archived = {job_id: item for item in archived_items if (job_id := job_id_of(item))}
    current: dict[str, dict[str, dict[str, Any]]] = {channel: {} for channel in CHANNELS}
    for channel, source_name in (("mobile_app", "mobile_recommendations"), ("pc_web", "pc_recommendations")):
        for item in list_jobs(load_json(root / SOURCES[source_name], [])):
            if job_id := job_id_of(item):
                current[channel][job_id] = item
    chat = object_jobs(load_json(root / SOURCES["chat"], {"jobs": {}}))
    outreach = object_jobs(load_json(root / SOURCES["outreach"], {"jobs": {}}))
    queue_payload = load_json(root / SOURCES["queue"], {"items": []})
    queue_items = queue_payload.get("items", []) if isinstance(queue_payload, dict) else []
    if not isinstance(queue_items, list):
        raise ValueError("outreach-queue.json 的 items 必须是数组")
    queue = {job_id: item for item in queue_items if (job_id := job_id_of(item))}
    profile = load_json(root / SOURCES["profile"], {})
    exclusions = excluded_ids(profile)
    resume: dict[str, dict[str, dict[str, Any]]] = {}
    for channel, source_name in (("mobile_app", "mobile_resume"), ("pc_web", "pc_resume")):
        manifest = load_json(root / SOURCES[source_name], {"generated": []})
        generated = manifest.get("generated", []) if isinstance(manifest, dict) else []
        if not isinstance(generated, list):
            raise ValueError(f"{source_name} 的 generated 必须是数组")
        resume[channel] = {job_id: item for item in generated if isinstance(item, dict) and (job_id := job_id_of(item))}
    after = source_fingerprint(root)
    if before != after:
        raise RuntimeError("岗位池事实源正在更新，本次未建立不一致索引；请重试")

    ids = set(registry) | set(archived) | set(chat) | set(outreach) | set(queue) | exclusions
    ids.update(job_id for item in masters if (job_id := job_id_of(item)))
    for channel in CHANNELS:
        ids.update(current[channel])
        ids.update(resume[channel])
    records: dict[str, dict[str, Any]] = {}
    channels: dict[str, dict[str, Any]] = {}
    for job_id in sorted(ids):
        master = next((item for item in masters if job_id_of(item) == job_id), {})
        archive = archived.get(job_id, {})
        registry_entry = registry.get(job_id, {})
        current_states = {channel: current[channel].get(job_id) for channel in CHANNELS}
        channel_names = set(master.get("channels") or []) | set(archive.get("channels") or [])
        channel_names.update(channel for channel in CHANNELS if current_states[channel] or (archive.get("channel_states") or {}).get(channel))
        if master.get("channel") in CHANNELS:
            channel_names.add(master["channel"])
        channel_names = [channel for channel in CHANNELS if channel in channel_names]
        states = [compact_channel(job_id, channel, master, archive, current_states[channel], resume[channel], job_id in exclusions) for channel in channel_names]
        channels[job_id] = {state["channel"]: state for state in states}
        current_channel_names = [channel for channel in CHANNELS if current_states[channel]]
        candidates = [state for state in states if state["in_current"]] or states
        primary = max(candidates, key=lambda state: (state["score"] is not None, state["score"] if state["score"] is not None else float("-inf")), default={})
        chat_state = chat.get(job_id, {})
        sent = outreach.get(job_id, {})
        queue_state = queue.get(job_id, {})
        queue_status = str(queue_state.get("status") or "not_queued")
        png_sent = sent.get("pngSent") is True
        greeting_sent = sent.get("greetingSent") is True
        pdf_sent = sent.get("pdfSent") is True
        if job_id in exclusions:
            outreach_status = "excluded"
        elif png_sent and greeting_sent and pdf_sent:
            outreach_status = "already_sent"
        elif png_sent and greeting_sent:
            outreach_status = "partial_pdf"
        elif png_sent and pdf_sent:
            outreach_status = "partial_png_pdf"
        elif greeting_sent and pdf_sent:
            outreach_status = "partial_greeting_pdf"
        elif png_sent:
            outreach_status = "partial_png"
        elif greeting_sent:
            outreach_status = "partial_greeting"
        elif pdf_sent:
            outreach_status = "partial_pdf_only"
        elif chat_state.get("status") == "contacted":
            outreach_status = "already_contacted"
        elif queue_status in {"ready", "needs_resume", "unknown", "already_contacted", "already_sent"}:
            outreach_status = queue_status
        else:
            outreach_status = "not_queued"
        current_recommended = any(current_states[channel] and current_states[channel].get("recommended") is True for channel in CHANNELS)
        current_eligible = any(current_states[channel] and current_states[channel].get("eligible") is True for channel in CHANNELS)
        semantic_complete = any(current_states[channel] and current_states[channel].get("semantic_status") == "complete" for channel in CHANNELS)
        resume_status = "validated" if any(state["resume_validated"] for state in states) else "generated" if any(state["resume_status"] == "generated" for state in states) else "missing"
        evidence = chat_state.get("evidence") or {}
        locator = chat_state.get("locator") or {}
        records[job_id] = {
            "job_id": job_id,
            "job_number": master.get("job_number") or archive.get("job_number") or registry_entry.get("job_number"),
            "title": master.get("title") or archive.get("title") or registry_entry.get("title") or queue_state.get("title") or sent.get("title"),
            "company": master.get("company") or archive.get("company") or registry_entry.get("company") or queue_state.get("company") or sent.get("company"),
            "hr_name": chat_state.get("hr_name") or master.get("hr_name") or (current_states.get("mobile_app") or {}).get("hr_name"),
            "location": master.get("location") or archive.get("location") or primary.get("location"),
            "url": master.get("url") or archive.get("url") or registry_entry.get("url") or evidence.get("url"),
            "channels": channel_names,
            "current_channels": current_channel_names,
            "current_pool": int(bool(current_channel_names)),
            "in_archive": int(job_id in archived),
            "score": primary.get("score"),
            "score_channel": primary.get("channel"),
            "rule_score": primary.get("rule_score"),
            "semantic_score": primary.get("semantic_score"),
            "base_score": primary.get("base_score"),
            "related_role_bonus": primary.get("related_role_bonus"),
            "large_company_bonus": primary.get("large_company_bonus"),
            "gap_penalty": primary.get("gap_penalty"),
            "recommended": int(job_id not in exclusions and current_recommended) if current_channel_names else None,
            "eligible": int(current_eligible) if current_channel_names else None,
            "semantic_status": "complete" if semantic_complete else (primary.get("semantic_status") if current_channel_names else None),
            "recommendation_excluded": int(job_id in exclusions),
            "stage": archive.get("stage") or "未推进",
            "stage_updated_at": archive.get("stage_updated_at"),
            "collected": optional_bool(master.get("collected")),
            "applied": optional_bool(master.get("applied")),
            "chat_status": chat_state.get("status") or "unknown",
            "identity_verified": optional_bool(chat_state.get("identityVerified")),
            "chat_checked_at": chat_state.get("checkedAt"),
            "chat_url": evidence.get("url"),
            "chat_button": evidence.get("chatButton"),
            "locator": {key: locator.get(key) for key in ("query", "city", "listCompany", "canonicalUrl", "hrName") if locator.get(key) not in (None, "")},
            "queue_status": queue_status,
            "queue_reason": queue_state.get("reason"),
            "outreach_status": outreach_status,
            "png_sent": int(png_sent),
            "greeting_sent": int(greeting_sent),
            "pdf_sent": int(pdf_sent),
            "resume_status": resume_status,
            "resume_validated": int(resume_status == "validated"),
            "recommendation_count": int(archive.get("recommendation_count") or 0),
            "last_recommended_at": archive.get("last_recommended_at") or primary.get("last_recommended_at"),
            "outreach_detail": {
                "updatedAt": sent.get("updatedAt"), "pngSentAt": sent.get("pngSentAt"),
                "greetingSentAt": sent.get("greetingSentAt"), "pdfSentAt": sent.get("pdfSentAt"),
                "pdfAttemptedAt": sent.get("pdfAttemptedAt"),
                "pdfRequestPendingConfirmation": sent.get("pdfRequestPendingConfirmation") is True,
                "skipped": sent.get("skipped") is True,
                "skipReason": sent.get("skipReason"), "lastError": sent.get("lastError"),
            },
        }
    return records, channels, {"fingerprint": after, "builtAt": now_iso()}


SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, job_number TEXT UNIQUE, title TEXT, company TEXT, hr_name TEXT,
    location TEXT, url TEXT, channels_json TEXT NOT NULL, current_channels_json TEXT NOT NULL,
    current_pool INTEGER NOT NULL, in_archive INTEGER NOT NULL, score REAL, score_channel TEXT,
    rule_score REAL, semantic_score REAL, base_score REAL, related_role_bonus REAL,
    large_company_bonus REAL, gap_penalty REAL, recommended INTEGER, eligible INTEGER,
    semantic_status TEXT, recommendation_excluded INTEGER NOT NULL, stage TEXT, stage_updated_at TEXT,
    collected INTEGER, applied INTEGER, chat_status TEXT, identity_verified INTEGER,
    chat_checked_at TEXT, chat_url TEXT, chat_button TEXT, locator_json TEXT NOT NULL,
    queue_status TEXT, queue_reason TEXT, outreach_status TEXT NOT NULL,
    png_sent INTEGER NOT NULL, greeting_sent INTEGER NOT NULL, pdf_sent INTEGER NOT NULL, resume_status TEXT,
    resume_validated INTEGER NOT NULL, recommendation_count INTEGER, last_recommended_at TEXT,
    outreach_detail_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_channels (
    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
    channel TEXT NOT NULL, in_current INTEGER NOT NULL, recommended INTEGER, eligible INTEGER,
    score REAL, rule_score REAL, semantic_score REAL, base_score REAL, related_role_bonus REAL,
    large_company_bonus REAL, gap_penalty REAL, semantic_status TEXT, sources_json TEXT NOT NULL,
    queries_json TEXT NOT NULL, archive_recommendation_count INTEGER, last_recommended_at TEXT,
    resume_status TEXT, resume_validated INTEGER NOT NULL, output_dir TEXT, docx TEXT, png TEXT,
    greeting TEXT, PRIMARY KEY (job_id, channel)
);
CREATE INDEX IF NOT EXISTS idx_jobs_number ON jobs(job_number);
CREATE INDEX IF NOT EXISTS idx_jobs_current_score ON jobs(current_pool, recommended, score DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_outreach ON jobs(outreach_status, current_pool);
CREATE INDEX IF NOT EXISTS idx_jobs_chat ON jobs(chat_status, identity_verified);
CREATE INDEX IF NOT EXISTS idx_jobs_stage ON jobs(stage);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company);
CREATE INDEX IF NOT EXISTS idx_channels_current ON job_channels(channel, in_current, recommended, score DESC);
"""

JOB_COLUMNS = [
    "job_id", "job_number", "title", "company", "hr_name", "location", "url", "channels",
    "current_channels", "current_pool", "in_archive", "score", "score_channel", "rule_score",
    "semantic_score", "base_score", "related_role_bonus", "large_company_bonus", "gap_penalty",
    "recommended", "eligible", "semantic_status", "recommendation_excluded", "stage",
    "stage_updated_at", "collected", "applied", "chat_status", "identity_verified", "chat_checked_at",
    "chat_url", "chat_button", "locator", "queue_status", "queue_reason", "outreach_status",
    "png_sent", "greeting_sent", "pdf_sent", "resume_status", "resume_validated", "recommendation_count",
    "last_recommended_at", "outreach_detail",
]
CHANNEL_COLUMNS = [
    "job_id", "channel", "in_current", "recommended", "eligible", "score", "rule_score",
    "semantic_score", "base_score", "related_role_bonus", "large_company_bonus", "gap_penalty",
    "semantic_status", "sources", "queries", "archive_recommendation_count", "last_recommended_at",
    "resume_status", "resume_validated", "output_dir", "docx", "png", "greeting",
]


def insert_rows(connection: sqlite3.Connection, table: str, columns: list[str], rows: Iterable[dict[str, Any]]) -> None:
    sql_columns = [f"{column}_json" if column in {"channels", "current_channels", "locator", "outreach_detail", "sources", "queries"} else column for column in columns]
    values = []
    for row in rows:
        values.append(tuple(json.dumps(row.get(column), ensure_ascii=False) if column in {"channels", "current_channels", "locator", "outreach_detail", "sources", "queries"} else row.get(column) for column in columns))
    connection.executemany(f"INSERT INTO {table} ({','.join(sql_columns)}) VALUES ({','.join('?' for _ in columns)})", values)


def write_snapshot(connection: sqlite3.Connection, root: Path) -> dict[str, Any]:
    records, channels, metadata = build_snapshot(root)
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM job_channels")
        connection.execute("DELETE FROM jobs")
        insert_rows(connection, "jobs", JOB_COLUMNS, records.values())
        insert_rows(connection, "job_channels", CHANNEL_COLUMNS, (state for job_channels in channels.values() for state in job_channels.values()))
        connection.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('schema_version',?)", (SCHEMA_VERSION,))
        connection.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('source_fingerprint',?)", (json.dumps(metadata["fingerprint"], ensure_ascii=False, sort_keys=True),))
        connection.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('built_at',?)", (metadata["builtAt"],))
    return {"jobCount": len(records), "channelCount": sum(len(items) for items in channels.values()), "builtAt": metadata["builtAt"]}


def decode_job(row: sqlite3.Row, detailed: bool = False) -> dict[str, Any]:
    item = dict(row)
    for column in ("channels", "current_channels", "locator", "outreach_detail"):
        key = f"{column}_json"
        if key in item:
            item[column] = json.loads(item.pop(key))
    for column in ("current_pool", "in_archive", "recommended", "eligible", "recommendation_excluded", "identity_verified", "png_sent", "greeting_sent", "pdf_sent", "resume_validated"):
        if item.get(column) is not None:
            item[column] = bool(item[column])
    if not detailed:
        for column in ("locator", "outreach_detail", "chat_url", "chat_button", "queue_reason"):
            item.pop(column, None)
    return item


def decode_channel(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    for column in ("sources", "queries"):
        item[column] = json.loads(item.pop(f"{column}_json"))
    for column in ("in_current", "recommended", "eligible", "resume_validated"):
        if item.get(column) is not None:
            item[column] = bool(item[column])
    return item


class JobPool:
    def __init__(self, workspace: Path, refresh: bool = True):
        self.root = data_root(workspace)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / INDEX_NAME
        self.connection = sqlite3.connect(self.path, timeout=5)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(SCHEMA)
        # 旧索引没有新增发送字段时，仅重建派生表；原始 JSON 事实源保持不变。
        job_columns = {row[1] for row in self.connection.execute("PRAGMA table_info(jobs)")}
        if "pdf_sent" not in job_columns:
            self.connection.executescript("DROP TABLE IF EXISTS job_channels; DROP TABLE IF EXISTS jobs;")
            self.connection.executescript(SCHEMA)
        self.rebuilt = False
        self.refresh_ms = 0.0
        if refresh:
            self.refresh()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def refresh(self, force: bool = False) -> bool:
        started = time.perf_counter()
        expected = json.dumps(source_fingerprint(self.root), ensure_ascii=False, sort_keys=True)
        stored = self.connection.execute("SELECT value FROM metadata WHERE key='source_fingerprint'").fetchone()
        version = self.connection.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if not force and stored and version and stored[0] == expected and version[0] == SCHEMA_VERSION:
            return False
        write_snapshot(self.connection, self.root)
        self.rebuilt = True
        self.refresh_ms = (time.perf_counter() - started) * 1000
        return True

    def metadata(self) -> dict[str, Any]:
        built = self.connection.execute("SELECT value FROM metadata WHERE key='built_at'").fetchone()
        return {"index": str(self.path), "builtAt": built[0] if built else None, "rebuilt": self.rebuilt, "refreshMs": round(self.refresh_ms, 3)}

    def get(self, reference: str) -> dict[str, Any] | None:
        value = str(reference or "").strip()
        row = self.connection.execute("SELECT * FROM jobs WHERE job_id=? OR UPPER(job_number)=UPPER(?)", (value, value)).fetchone()
        if row is None:
            return None
        result = decode_job(row, detailed=True)
        result["channel_states"] = [decode_channel(item) for item in self.connection.execute("SELECT * FROM job_channels WHERE job_id=? ORDER BY channel", (result["job_id"],))]
        return result

    def list(self, args: argparse.Namespace) -> dict[str, Any]:
        conditions: list[str] = []
        parameters: list[Any] = []
        if args.scope == "current":
            conditions.append("current_pool=1")
        elif args.scope == "archive":
            conditions.append("in_archive=1")
        for argument, column in (("stage", "stage"), ("chat", "chat_status"), ("outreach", "outreach_status"), ("queue", "queue_status"), ("semantic", "semantic_status"), ("resume", "resume_status")):
            value = getattr(args, argument)
            if value:
                conditions.append(f"{column}=?")
                parameters.append(value)
        for argument, column in (("recommended", "recommended"), ("eligible", "eligible"), ("excluded", "recommendation_excluded")):
            value = getattr(args, argument)
            if value is not None:
                conditions.append(f"{column}=?")
                parameters.append(int(value))
        if args.min_score is not None:
            conditions.append("score>=?")
            parameters.append(args.min_score)
        if args.max_score is not None:
            conditions.append("score<?")
            parameters.append(args.max_score)
        if args.channel:
            conditions.append("EXISTS (SELECT 1 FROM job_channels jc WHERE jc.job_id=jobs.job_id AND jc.channel=? AND jc.in_current=1)")
            parameters.append(args.channel)
        if args.company:
            conditions.append("company LIKE ? ESCAPE '\\'")
            parameters.append(f"%{like_escape(args.company)}%")
        if args.query:
            pattern = f"%{like_escape(args.query)}%"
            conditions.append("(title LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\' OR hr_name LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\' OR job_id LIKE ? ESCAPE '\\' OR job_number LIKE ? ESCAPE '\\')")
            parameters.extend([pattern] * 6)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        total = self.connection.execute(f"SELECT COUNT(*) FROM jobs{where}", parameters).fetchone()[0]
        sort_columns = {"score": "score", "updated": "last_recommended_at", "job-number": "job_number", "company": "company", "title": "title"}
        direction = "ASC" if args.asc else "DESC"
        order = sort_columns[args.sort]
        rows = self.connection.execute(
            f"SELECT * FROM jobs{where} ORDER BY {order} {direction} NULLS LAST, job_id ASC LIMIT ? OFFSET ?",
            [*parameters, args.limit, args.offset],
        ).fetchall()
        return {"ok": True, **self.metadata(), "total": total, "count": len(rows), "offset": args.offset, "items": [decode_job(row) for row in rows]}

    def summary(self) -> dict[str, Any]:
        actionable_where = "current_pool=1 AND recommendation_excluded=0 AND EXISTS (SELECT 1 FROM job_channels jc WHERE jc.job_id=jobs.job_id AND jc.in_current=1 AND jc.recommended=1 AND jc.eligible=1 AND jc.semantic_status='complete' AND jc.score>=60)"
        outreach = Counter(row[0] for row in self.connection.execute(f"SELECT outreach_status FROM jobs WHERE {actionable_where}"))
        stages = Counter(row[0] for row in self.connection.execute("SELECT stage FROM jobs WHERE current_pool=1"))
        channels = {channel: self.connection.execute("SELECT COUNT(DISTINCT job_id) FROM job_channels WHERE channel=? AND in_current=1", (channel,)).fetchone()[0] for channel in CHANNELS}
        return {
            "ok": True, **self.metadata(),
            "counts": {
                "total": self.connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                "currentPool": self.connection.execute("SELECT COUNT(*) FROM jobs WHERE current_pool=1").fetchone()[0],
                "archive": self.connection.execute("SELECT COUNT(*) FROM jobs WHERE in_archive=1").fetchone()[0],
                "recommended": self.connection.execute("SELECT COUNT(*) FROM jobs WHERE current_pool=1 AND recommended=1").fetchone()[0],
                "actionableOver60": self.connection.execute(f"SELECT COUNT(*) FROM jobs WHERE {actionable_where}").fetchone()[0],
            },
            "actionableOutreach": dict(sorted(outreach.items())),
            "currentStages": dict(sorted(stages.items())),
            "currentChannels": channels,
        }


def like_escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def print_table(items: list[dict[str, Any]]) -> None:
    headers = ("编号", "分数", "岗位", "公司", "推进阶段", "沟通状态")
    rows = [[str(item.get(key) if item.get(key) is not None else "-") for key in ("job_number", "score", "title", "company", "stage", "outreach_status")] for item in items]
    widths = [max(len(headers[index]), *(len(row[index]) for row in rows)) if rows else len(headers[index]) for index in range(len(headers))]
    print(" | ".join(header.ljust(widths[index]) for index, header in enumerate(headers)))
    print("-+-".join("-" * width for width in widths))
    for row in rows:
        print(" | ".join(value.ljust(widths[index]) for index, value in enumerate(row)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("rebuild", "summary", "get", "list"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--ref", help="真实 job_id 或稳定 J000001 编号")
    parser.add_argument("--scope", choices=("current", "archive", "all"), default="current")
    parser.add_argument("--query")
    parser.add_argument("--company")
    parser.add_argument("--channel", choices=CHANNELS)
    parser.add_argument("--min-score", type=float)
    parser.add_argument("--max-score", type=float, help="分数上限，不含该值")
    parser.add_argument("--stage")
    parser.add_argument("--chat", choices=("uncontacted", "contacted", "unknown"))
    parser.add_argument("--outreach", choices=OUTREACH_STATUSES)
    parser.add_argument("--queue")
    parser.add_argument("--semantic")
    parser.add_argument("--resume", choices=("missing", "generated", "validated"))
    parser.add_argument("--recommended", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--eligible", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--excluded", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--sort", choices=("score", "updated", "job-number", "company", "title"), default="score")
    parser.add_argument("--asc", action="store_true")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--format", choices=("json", "table"), default="json")
    args = parser.parse_args()
    if not 1 <= args.limit <= 500:
        parser.error("--limit 必须为 1–500")
    if args.offset < 0:
        parser.error("--offset 不能为负数")
    if args.min_score is not None and args.max_score is not None and args.min_score >= args.max_score:
        parser.error("--min-score 必须小于 --max-score")
    try:
        started = time.perf_counter()
        with JobPool(args.workspace, refresh=args.command != "rebuild") as pool:
            if args.command == "rebuild":
                pool.refresh(force=True)
                result = {"ok": True, **pool.metadata(), **pool.summary()["counts"]}
            elif args.command == "summary":
                result = pool.summary()
            elif args.command == "get":
                if not args.ref:
                    parser.error("get 需要 --ref")
                item = pool.get(args.ref)
                result = {"ok": item is not None, **pool.metadata(), "item": item}
                if item is None:
                    print(json.dumps(result, ensure_ascii=False, indent=2))
                    return 2
            else:
                result = pool.list(args)
        result["queryMs"] = round((time.perf_counter() - started) * 1000, 3)
        if args.format == "table" and args.command == "list":
            print(f"共 {result['total']} 条，本页 {result['count']} 条；索引重建：{result['rebuilt']}")
            print_table(result["items"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
