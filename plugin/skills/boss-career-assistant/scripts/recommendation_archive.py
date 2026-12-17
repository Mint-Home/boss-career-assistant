#!/usr/bin/env python3
"""持久推荐岗位档案：按真实 job_id 累积双通道推荐，并保守维护推进阶段。"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any

CHANNELS = ("pc_web", "mobile_app")
STAGES = ("未推进", "已制作简历", "已投递简历", "待回复", "已回复")
MANUAL_PROTECTED_STAGES = {"待回复", "已回复"}
ARCHIVE_NAME = "recommendation-archive.json"
JOB_REGISTRY_SPEC = importlib.util.spec_from_file_location("job_registry", Path(__file__).resolve().with_name("job_registry.py"))
JOB_REGISTRY = importlib.util.module_from_spec(JOB_REGISTRY_SPEC)
JOB_REGISTRY_SPEC.loader.exec_module(JOB_REGISTRY)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def data_root(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / "boss-career-data"


def archive_path(workspace: Path) -> Path:
    return data_root(workspace) / ARCHIVE_NAME


def empty_archive() -> dict[str, Any]:
    return {"version": 1, "updatedAt": None, "stages": list(STAGES), "jobs": []}


def load_archive(workspace: Path) -> dict[str, Any]:
    archive = read_json(archive_path(workspace), empty_archive())
    if not isinstance(archive, dict) or not isinstance(archive.get("jobs"), list):
        raise ValueError("推荐岗位档案格式无效")
    archive.setdefault("version", 1)
    archive.setdefault("stages", list(STAGES))
    return archive


def safe_component(value: Any) -> str:
    label = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "-", str(value or "未命名岗位")).strip(" .")
    return re.sub(r"\s+", " ", label)[:120] or "未命名岗位"


def valid_job_id(value: Any) -> str:
    job_id = str(value or "").strip()
    if not job_id or job_id.casefold() in {"none", "null", "unknown", "undefined"}:
        raise ValueError("推荐档案只接受非空的真实 job_id")
    if job_id.casefold().startswith(("fake-", "temp-", "placeholder-")):
        raise ValueError(f"拒绝占位岗位 ID：{job_id}")
    return job_id


def valid_channel(value: Any) -> str:
    channel = str(value or "").strip()
    if channel not in CHANNELS:
        raise ValueError(f"通道必须是 {' / '.join(CHANNELS)}")
    return channel


def unique(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        label = str(value or "").strip()
        if label and label not in seen:
            seen.add(label)
            result.append(label)
    return result


def stage_distribution(archive: dict[str, Any]) -> dict[str, int]:
    counts = Counter(str(job.get("stage") or "未推进") for job in archive["jobs"])
    return {stage: counts.get(stage, 0) for stage in STAGES}


def update_summary(archive: dict[str, Any]) -> None:
    archive["updatedAt"] = now_iso()
    archive["totalCount"] = len(archive["jobs"])
    archive["stageDistribution"] = stage_distribution(archive)
    archive["channelDistribution"] = {
        channel: sum(channel in (job.get("channels") or []) for job in archive["jobs"])
        for channel in CHANNELS
    }


def manifest_outputs(root: Path) -> dict[tuple[str, str], Path]:
    outputs: dict[tuple[str, str], Path] = {}
    for channel in CHANNELS:
        manifest = read_json(root / f"resume-generation-manifest.{channel}.json", {}) or {}
        for item in manifest.get("generated", []):
            try:
                job_id = valid_job_id(item.get("job_id"))
            except ValueError:
                continue
            docx = item.get("docx")
            if docx:
                outputs[(channel, job_id)] = Path(docx).expanduser().resolve().parent
    return outputs


def collect_resume_outputs(root: Path, record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    known = manifest_outputs(root)
    result: dict[str, dict[str, Any]] = {}
    for channel in record.get("channels") or []:
        if channel not in CHANNELS:
            continue
        state = (record.get("channel_states") or {}).get(channel, {})
        configured = state.get("output_dir")
        key = (channel, record["job_id"])
        manifest_verified = key in known
        directory = known.get(key) or (Path(configured) if configured else None)
        if directory is None:
            directory = root / "outputs" / channel / f"{safe_component(record.get('company'))}-{safe_component(record.get('title'))}"
        directory = directory.expanduser().resolve()
        profile = read_json(root / "profile.json", {}) or {}
        candidate = profile.get("candidate", {}) if isinstance(profile, dict) else {}
        resume_prefix = candidate.get("resume_file_stem") or candidate.get("display_name") or "候选人"
        file_stem = f"{safe_component(resume_prefix)}_{safe_component(record.get('title'))}"
        files = {
            "html": directory / f"{file_stem}.html",
            "docx": directory / f"{file_stem}.docx",
            "pdf": directory / f"{file_stem}.pdf",
            "png": directory / f"{file_stem}.png",
            "summary": directory / "匹配摘要.md",
            "greeting": directory / "打招呼语.txt",
        }
        output = {
            "output_dir": str(directory),
            # 同名目录不能证明属于当前 job_id；自动推进只接受清单内的真实岗位映射。
            **{kind: str(path) if manifest_verified and path.is_file() else None for kind, path in files.items()},
        }
        result[channel] = output
        state["output_dir"] = str(directory)
        state["resume_outputs"] = output
    return result


def applied_evidence(root: Path, job_id: str, record: dict[str, Any]) -> list[str]:
    evidence: list[str] = []
    account = read_json(root / "account-jobs.json", {}) or {}
    for item in account.get("applied", []):
        if str(item.get("job_id") or "").strip() == job_id and item.get("applied") is True:
            evidence.append(str(item.get("status_evidence") or "BOSS 已投递列表明确记录 applied=true"))
    for channel, state in (record.get("channel_states") or {}).items():
        if state.get("already_applied") is True:
            evidence.append(f"{channel} 推荐快照明确记录 applied=true")
    outreach = read_json(root / "outreach-results.json", {}) or {}
    sent = (outreach.get("jobs", {}) or {}).get(job_id, {}) or {}
    # 真实 PNG 送达或 PDF 请求／响应提交均证明简历已投递；本地文件、空会话或打招呼语不构成投递证据。
    channel = str(sent.get("channel") or "").strip()
    channel_label = {"mobile_app": "手机 BOSS", "pc_web": "BOSS 网页端"}.get(channel, "BOSS")
    if sent.get("pngSent") is True:
        evidence.append(str(sent.get("pngEvidence") or f"{channel_label} 真实会话中的岗位简历 PNG 已送达"))
    if sent.get("pdfSent") is True:
        delivery = (sent.get("evidence") or {}).get("pdfDelivery") or {}
        evidence.append(str(delivery.get("completionBasis") or f"{channel_label} PDF 简历请求或响应已提交"))
    return unique(evidence)


def change_stage(record: dict[str, Any], stage: str, evidence: list[str], source: str) -> bool:
    previous = record.get("stage") or "未推进"
    changed = previous != stage or record.get("stage_evidence") != evidence
    record["stage"] = stage
    record["stage_evidence"] = evidence
    record["stage_source"] = source
    if changed:
        timestamp = now_iso()
        record["stage_updated_at"] = timestamp
        history = list(record.get("stage_history") or [])
        history.append({
            "from": previous,
            "to": stage,
            "updated_at": timestamp,
            "evidence": evidence,
            "source": source,
        })
        record["stage_history"] = history
    else:
        record.setdefault("stage_updated_at", now_iso())
    return changed


def refresh_archive_stages(workspace: Path, archive: dict[str, Any]) -> dict[str, Any]:
    root = data_root(workspace)
    changed = 0
    for record in archive["jobs"]:
        record["resume_outputs"] = collect_resume_outputs(root, record)
        if record.get("stage") in MANUAL_PROTECTED_STAGES and record.get("stage_source") == "manual":
            continue
        applied = applied_evidence(root, record["job_id"], record)
        generated = [
            f"{channel} 本地 DOCX：{output['docx']}"
            for channel, output in (record.get("resume_outputs") or {}).items()
            if output.get("docx")
        ]
        if applied:
            changed += change_stage(record, "已投递简历", applied, "account_evidence")
        elif generated:
            changed += change_stage(record, "已制作简历", generated, "local_docx")
        else:
            changed += change_stage(record, "未推进", ["尚无对应通道 DOCX 或真实投递证据；沟通状态不用于推断回复阶段"], "automatic")
    update_summary(archive)
    archive["lastStageRefresh"] = {"changedCount": changed, "rule": "仅真实投递证据或本地 DOCX 自动推进；手动待回复／已回复不降级"}
    return archive


def refresh_stages(workspace: Path) -> dict[str, Any]:
    archive = refresh_archive_stages(workspace, load_archive(workspace))
    write_json(archive_path(workspace), archive)
    return {
        "ok": True,
        "archive": str(archive_path(workspace)),
        "totalCount": archive["totalCount"],
        "stageDistribution": archive["stageDistribution"],
        "changedCount": archive["lastStageRefresh"]["changedCount"],
    }


def sync_recommendations(
    workspace: Path,
    channel: str,
    recommendations: list[dict[str, Any]],
    source: Path | None = None,
) -> dict[str, Any]:
    channel = valid_channel(channel)
    if not isinstance(recommendations, list):
        raise ValueError("推荐输入必须是 JSON 数组")
    # 同一输入中的重复岗位只记作一次推荐观察。
    deduplicated: dict[str, dict[str, Any]] = {}
    for item in recommendations:
        if not isinstance(item, dict):
            raise ValueError("推荐记录必须是 JSON 对象")
        deduplicated[valid_job_id(item.get("job_id"))] = item
    archive = load_archive(workspace)
    records = {valid_job_id(item.get("job_id")): item for item in archive["jobs"]}
    timestamp = now_iso()
    added = 0
    updated = 0
    root = data_root(workspace)
    stored_jobs = read_json(root / "jobs.json", []) or []
    number_map = JOB_REGISTRY.register_jobs(workspace, list(stored_jobs) + list(archive["jobs"]) + list(deduplicated.values()))
    for job_id, item in deduplicated.items():
        record = records.get(job_id)
        if record is None:
            record = {
                "job_id": job_id,
                "first_recommended_at": timestamp,
                "stage": "未推进",
                "stage_updated_at": timestamp,
                "stage_evidence": [],
                "stage_source": "automatic",
                "channel_states": {},
                "channels": [],
            }
            records[job_id] = record
            archive["jobs"].append(record)
            added += 1
        else:
            updated += 1
        record["job_number"] = number_map[job_id]
        for field in ("title", "company", "url", "location"):
            if item.get(field) not in (None, ""):
                record[field] = item[field]
        record["last_recommended_at"] = timestamp
        channels = list(record.get("channels") or [])
        if channel not in channels:
            channels.append(channel)
        record["channels"] = channels
        state = dict((record.get("channel_states") or {}).get(channel) or {})
        state.update({
            "first_recommended_at": state.get("first_recommended_at") or timestamp,
            "last_recommended_at": timestamp,
            "recommendation_count": int(state.get("recommendation_count") or 0) + 1,
            "score": item.get("score"),
            "rule_score": item.get("rule_score"),
            "semantic_score": item.get("semantic_score"),
            "base_score": item.get("base_score"),
            "related_role_bonus": item.get("related_role_bonus"),
            "large_company_bonus": item.get("large_company_bonus"),
            "score_before_gap_penalty": item.get("score_before_gap_penalty"),
            "gap_penalty": item.get("gap_penalty", 0),
            "gap_penalty_raw": item.get("gap_penalty_raw", 0),
            "gap_penalty_cap": item.get("gap_penalty_cap", 0),
            "gap_penalty_details": item.get("gap_penalty_details") or [],
            "recommended": bool(item.get("recommended")),
            "eligible": item.get("eligible"),
            "semantic_status": item.get("semantic_status"),
            "sources": item.get("sources") or ([item.get("source")] if item.get("source") else []),
            "queries": item.get("queries") or [],
            "already_applied": item.get("already_applied"),
            "snapshot": str(source.resolve()) if source else None,
            "output_dir": str(root / "outputs" / channel / f"{safe_component(record.get('company'))}-{safe_component(record.get('title'))}"),
        })
        state["highest_score"] = max(
            [float(value) for value in (state.get("highest_score"), item.get("score")) if isinstance(value, (int, float))] or [0]
        )
        record.setdefault("channel_states", {})[channel] = state
        record["recommendation_count"] = sum(
            int(value.get("recommendation_count") or 0)
            for value in record["channel_states"].values()
        )
    archive["jobs"].sort(key=lambda item: (item.get("last_recommended_at") or "", item["job_id"]), reverse=True)
    before = dict(archive.get("stageDistribution") or {})
    archive = refresh_archive_stages(workspace, archive)
    write_json(archive_path(workspace), archive)
    return {
        "ok": True,
        "archive": str(archive_path(workspace)),
        "channel": channel,
        "inputCount": len(deduplicated),
        "addedCount": added,
        "updatedCount": updated,
        "totalCount": archive["totalCount"],
        "stageDistribution": archive["stageDistribution"],
        "previousStageDistribution": before,
    }


def sync_from_file(workspace: Path, channel: str, input_path: Path | None) -> dict[str, Any]:
    root = data_root(workspace)
    source = input_path.expanduser().resolve() if input_path else (
        root / "recommendations.json" if channel == "mobile_app" else root / "pc-channel" / "recommendations-current.json"
    )
    recommendations = read_json(source)
    return sync_recommendations(workspace, channel, recommendations, source)


def set_stage(workspace: Path, job_id: str, stage: str, evidence: str) -> dict[str, Any]:
    job_id = valid_job_id(job_id)
    if stage not in STAGES:
        raise ValueError(f"阶段必须是：{'、'.join(STAGES)}")
    evidence = str(evidence or "").strip()
    if not evidence:
        raise ValueError("手动更新阶段必须提供证据或备注")
    archive = load_archive(workspace)
    record = next((item for item in archive["jobs"] if item.get("job_id") == job_id), None)
    if record is None:
        raise ValueError(f"推荐档案中不存在岗位：{job_id}")
    change_stage(record, stage, [evidence], "manual")
    update_summary(archive)
    write_json(archive_path(workspace), archive)
    return {"ok": True, "job_id": job_id, "stage": stage, "stageEvidence": [evidence], "stageDistribution": archive["stageDistribution"]}


def archive_status(workspace: Path) -> dict[str, Any]:
    archive = load_archive(workspace)
    update_summary(archive)
    return {
        "ok": True,
        "archive": str(archive_path(workspace)),
        "totalCount": archive["totalCount"],
        "stageDistribution": archive["stageDistribution"],
        "channelDistribution": archive["channelDistribution"],
        "updatedAt": archive["updatedAt"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("sync", "refresh-stages", "set-stage", "status"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--channel", choices=CHANNELS)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--job-id")
    parser.add_argument("--stage", choices=STAGES)
    parser.add_argument("--evidence")
    args = parser.parse_args()
    try:
        if args.command == "sync":
            if not args.channel:
                raise ValueError("sync 必须指定 --channel")
            result = sync_from_file(args.workspace, args.channel, args.input)
        elif args.command == "refresh-stages":
            result = refresh_stages(args.workspace)
        elif args.command == "set-stage":
            result = set_stage(args.workspace, args.job_id or "", args.stage or "", args.evidence or "")
        else:
            result = archive_status(args.workspace)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
