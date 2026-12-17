#!/usr/bin/env python3
"""Build a fail-closed BOSS outreach queue; this command never sends messages."""
from __future__ import annotations
import argparse
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any

from assistant_data import non_intern_salary_violation
from outreach_state import required_send_sides, send_sides_complete

EXCLUSIONS_SPEC = importlib.util.spec_from_file_location("recommendation_exclusions", Path(__file__).resolve().with_name("recommendation_exclusions.py"))
EXCLUSIONS = importlib.util.module_from_spec(EXCLUSIONS_SPEC)
EXCLUSIONS_SPEC.loader.exec_module(EXCLUSIONS)
JOB_REGISTRY_SPEC = importlib.util.spec_from_file_location("job_registry", Path(__file__).resolve().with_name("job_registry.py"))
JOB_REGISTRY = importlib.util.module_from_spec(JOB_REGISTRY_SPEC)
JOB_REGISTRY_SPEC.loader.exec_module(JOB_REGISTRY)

CHANNELS = ("pc_web", "mobile_app")


def load(path: Path, default: Any = None) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def save(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def build_queue(workspace: Path) -> dict[str, Any]:
    data = workspace.expanduser().resolve() / "boss-career-data"
    profile = load(data / "profile.json", {}) or {}
    outreach = profile.get("outreach", {}) or {}
    required_sides = required_send_sides(outreach)
    minimum = float(outreach.get("minimum_score", profile.get("auto_favorite", {}).get("minimum_score", 60)))
    chat_payload = load(data / "job-chat-status.json", {}) or {}
    chat_jobs = chat_payload.get("jobs", {}) or {}
    previous = load(data / "outreach-results.json", {}) or {}
    previous_jobs = previous.get("jobs", {}) or {}
    jobs = load(data / "jobs.json", []) or []
    jobs_by_id = {str(item.get("job_id") or ""): item for item in jobs if str(item.get("job_id") or "").strip()}
    manifests = {}
    for channel in CHANNELS:
        manifest = load(data / f"resume-generation-manifest.{channel}.json", {}) or {}
        manifests[channel] = {str(item.get("job_id")): item for item in manifest.get("generated", [])}
    channel_recommendations = []
    for channel in CHANNELS:
        path = data / "recommendations.json" if channel == "mobile_app" else data / "pc-channel" / "recommendations-current.json"
        channel_recommendations.append((channel, load(path, []) or []))
    all_recommendations = [rec for _, records in channel_recommendations for rec in records if str(rec.get("job_id") or "").strip()]
    number_map = JOB_REGISTRY.register_jobs(data.parent, all_recommendations)

    items = []
    for channel, recommendations in channel_recommendations:
        for rec in recommendations:
            job_id = str(rec.get("job_id") or "").strip()
            source_job = jobs_by_id.get(job_id) or rec
            base = {
                "job_id": job_id, "job_number": number_map.get(job_id), "channel": channel,
                "title": rec.get("title"), "company": rec.get("company"), "score": rec.get("score"),
                "salary": source_job.get("salary"), "requiredComponents": list(required_sides),
            }
            if not job_id:
                items.append({**base, "status": "excluded", "reason": "真实 job_id 缺失"})
                continue
            if EXCLUSIONS.is_excluded(profile, job_id) or rec.get("recommendation_excluded") is True:
                items.append({**base, "status": "excluded", "reason": EXCLUSIONS.EXCLUDED_REASON, "recommendationExcluded": True})
                continue
            salary_reason = non_intern_salary_violation(source_job, profile)
            if salary_reason:
                items.append({**base, "status": "excluded", "reason": salary_reason, "salaryPolicyBlocked": True})
                continue
            if not rec.get("eligible") or not rec.get("recommended") or rec.get("semantic_status") != "complete" or float(rec.get("score") or 0) < minimum:
                items.append({**base, "status": "excluded", "reason": f"未达到 {minimum:g} 分推荐线或资格／语义不完整"})
                continue
            sent = previous_jobs.get(job_id, {}) or {}
            if send_sides_complete(sent, outreach):
                items.append({**base, "status": "already_sent", "reason": "已有 PNG、打招呼语与 PDF 的全部要求项完成证据；PDF 可为待对方确认的请求"})
                continue
            sent_sides = [side for side in required_sides if sent.get(f"{side}Sent")]
            if sent_sides:
                missing = [side for side in required_sides if side not in sent_sides]
                items.append({**base, "status": "partial", "reason": f"已有部分送达证据，禁止重发；仍缺：{', '.join(missing)}",
                              "sentComponents": sent_sides, "missingComponents": missing})
                continue
            chat = chat_jobs.get(job_id, {}) or {}
            if str(chat.get("job_id") or job_id) != job_id:
                items.append({**base, "status": "unknown", "reason": "聊天证据岗位 ID 不一致"})
                continue
            if chat.get("status") == "contacted":
                items.append({**base, "status": "already_contacted", "reason": "该 job_id 已有真实会话证据", "chatEvidence": chat.get("evidence")})
                continue
            if chat.get("status") != "uncontacted" or chat.get("identityVerified") is not True:
                items.append({**base, "status": "unknown", "reason": "缺少该 job_id 的明确未沟通证据"})
                continue
            resume = manifests.get(channel, {}).get(job_id, {}) or {}
            validation = resume.get("validation", {}) or {}
            paths = {side: Path(str(resume.get(side) or "")) for side in ("png", "pdf", "greeting")}
            gates = validation.get("docxGatePassed") and validation.get("pdfInspectPassed") and validation.get("visualReviewed")
            missing_artifacts = []
            if not gates:
                missing_artifacts.append("正式或视觉验收")
            for side in required_sides:
                path = paths[side]
                if not path.is_file():
                    missing_artifacts.append(side.upper())
                elif side == "greeting" and not path.read_text(encoding="utf-8-sig").strip():
                    missing_artifacts.append("打招呼语内容")
            if missing_artifacts:
                items.append({**base, "status": "needs_resume", "reason": f"发送要件不完整：{', '.join(missing_artifacts)}"})
                continue
            ready = {
                **base, "status": "ready", "reason": "身份已核验、岗位级未沟通、PDF／PNG 与文案验收通过",
                "hr_name": chat.get("hr_name") or rec.get("hr_name"),
                "chatCheckedAt": chat.get("checkedAt"), "chatEvidence": chat.get("evidence"),
                "locator": chat.get("locator") or {},
                "authorization": "仅可由用户当次明确授权的发送指令执行；每日任务不得自动发送",
            }
            for side in required_sides:
                ready[side] = str(paths[side].resolve())
            items.append(ready)
    counts = {key: sum(item["status"] == key for item in items) for key in ("ready", "needs_resume", "already_contacted", "already_sent", "partial", "unknown", "excluded")}
    result = {
        "ok": True, "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "minimumScore": minimum, "persistentOutreachEnabled": bool(outreach.get("enabled", False)),
        "requiredComponents": list(required_sides), "counts": counts, "items": items,
        "rule": "只读建队；发送需当次明确授权。真实 job_id、岗位级未沟通证据、DOCX/PDF 正式验收、PNG 视觉验收、PDF 文件与打招呼语缺一不可。",
    }
    save(data / "outreach-queue.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        result = build_queue(args.workspace)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
