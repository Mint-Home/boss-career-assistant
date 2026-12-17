import importlib.util
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

LIST_FIELDS = (
    "target_roles",
    "target_keywords",
    "skills",
    "preferred_locations",
    "acceptable_locations",
    "excluded_keywords",
    "excluded_companies",
)
WEIGHT_FIELDS = ("max_bonus", "source_job_exact", "related_role_exact", "related_role_synonym")
MATCH_LABELS = {"source_exact": "原岗位精确", "exact": "关联岗位精确", "synonym": "关联岗位同义"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def clean_list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} 必须是数组")
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{field} 中包含非文本值")
        normalized = " ".join(item.strip().split())
        key = normalized.casefold()
        if normalized and key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def bounded_number(value, field, minimum, maximum=None, allow_null=False):
    if value is None and allow_null:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} 必须是数字")
    if value < minimum or (maximum is not None and value > maximum):
        upper = f"–{maximum}" if maximum is not None else " 以上"
        raise ValueError(f"{field} 必须位于 {minimum}{upper}")
    return value


def normalized(value):
    return "".join(str(value or "").split()).casefold()


def unique_strings(values):
    result = []
    seen = set()
    for value in values:
        label = " ".join(str(value or "").strip().split())
        key = normalized(label)
        if label and key not in seen:
            seen.add(key)
            result.append(label)
    return result


def run_helper(script, workspace, operation):
    completed = subprocess.run(
        [sys.executable, str(script), operation, "--workspace", str(workspace)],
        cwd=str(workspace),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if completed.returncode != 0:
        evidence = (completed.stderr or completed.stdout or "未知错误")[-4000:]
        raise RuntimeError(f"assistant_data.py {operation} 失败：{evidence}")


def load_recommendation_exclusions(helper):
    path = helper.with_name("recommendation_exclusions.py")
    spec = importlib.util.spec_from_file_location("dashboard_recommendation_exclusions", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载推荐排除模块：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def current_settings(profile):
    auto_favorite = profile.get("auto_favorite", {})
    related = profile.get("related_role_scoring", {})
    settings = {field: profile.get(field, []) for field in LIST_FIELDS}
    settings.update({
        "remote_only": bool(profile.get("remote_only", False)),
        "min_salary_k": profile.get("min_salary_k"),
        "minimum_score": auto_favorite.get("minimum_score", 75),
        "daily_sync_time": profile.get("daily_sync_time", "00:00"),
        "snapshot_retention_days": profile.get("snapshot_retention_days", 7),
        "scoring_weights": dict(profile.get("scoring_weights", {})),
        "large_company_scoring": dict(profile.get("large_company_scoring", {})),
        "gap_scoring": dict(profile.get("gap_scoring", {})),
        "related_role_scoring": {
            "enabled": bool(related.get("enabled", True)),
            **{field: related.get(field, 0) for field in WEIGHT_FIELDS},
        },
    })
    return settings


def same_pool_job(entry, job):
    job_id = str(job.get("job_id") or "")
    if job_id and str(entry.get("job_id") or "") == job_id:
        return True
    return (
        normalized(entry.get("company")) == normalized(job.get("company"))
        and normalized(entry.get("job_title")) == normalized(job.get("title"))
    )


def add_to_preference_pool(profile, job, scored):
    pool = list(profile.get("preferred_job_pool", []))
    if any(isinstance(entry, dict) and same_pool_job(entry, job) for entry in pool):
        return False
    match_details = scored.get("match_details", {})
    role_matches = match_details.get("roles", {})
    related_roles = unique_strings(role_matches.get("exact", []) + role_matches.get("synonyms", []))
    related_roles = [role for role in related_roles if normalized(role) != normalized(job.get("title"))]
    related_keywords = unique_strings(scored.get("matched_keywords", []))
    entry = {
        "company": job.get("company") or scored.get("company") or "",
        "job_title": job.get("title") or scored.get("title") or "",
        "job_id": job.get("job_id") or scored.get("job_id"),
        "url": job.get("url") or scored.get("url") or "",
        "location": job.get("location") or "",
        "interaction_type": "手动加入",
        "priority": "high",
        "role_family": "／".join(related_roles[:3]) or "手动偏好岗位",
        "related_roles": related_roles,
        "related_keywords": related_keywords,
        "source": "看板岗位推荐手动加入",
        "added_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "note": "原岗位及当前 Profile 已命中的岗位方向用于搜索与标题加权；不代表新增技能或 BOSS 收藏。",
    }
    pool.append(entry)
    profile["preferred_job_pool"] = pool
    return True


def compact_hit(item, job):
    evidence = item.get("preference_evidence", [])
    return {
        "job_id": item.get("job_id"),
        "job_number": item.get("job_number") or job.get("job_number"),
        "title": item.get("title", ""),
        "company": item.get("company", ""),
        "url": item.get("url", ""),
        "location": job.get("location", ""),
        "base_score": item.get("base_score", 0),
        "score_before_gap_penalty": item.get("score_before_gap_penalty"),
        "gap_penalty": item.get("gap_penalty"),
        "gap_penalty_raw": item.get("gap_penalty_raw"),
        "gap_penalty_cap": item.get("gap_penalty_cap"),
        "gap_penalty_details": item.get("gap_penalty_details"),
        "related_role_bonus": item.get("related_role_bonus", 0),
        "score": item.get("score", 0),
        "recommended": bool(item.get("recommended")),
        "eligible": bool(item.get("eligible")),
        "semantic_status": item.get("semantic_status", "missing"),
        "matches": [
            {
                "source_company": entry.get("source_company"),
                "source_job_title": entry.get("source_job_title"),
                "matched_role": entry.get("matched_role"),
                "match_type": entry.get("match_type"),
                "match_label": MATCH_LABELS.get(entry.get("match_type"), entry.get("match_type")),
                "score": entry.get("score", 0),
            }
            for entry in evidence
        ],
    }


def preference_analytics(profile, plan, recommendations, jobs):
    pool = [entry for entry in profile.get("preferred_job_pool", []) if isinstance(entry, dict)]
    target_roles = {normalized(role) for role in profile.get("target_roles", [])}
    pool_queue = [entry for entry in plan.get("searchQueue", []) if str(entry.get("roleSource", "")).startswith("preferred_job_pool")]
    all_hits = [item for item in recommendations if item.get("preference_evidence")]
    hit_type_jobs = {key: set() for key in MATCH_LABELS}
    for item in all_hits:
        for evidence in item.get("preference_evidence", []):
            match_type = evidence.get("match_type")
            if match_type in hit_type_jobs:
                hit_type_jobs[match_type].add(str(item.get("job_id") or ""))

    compact_pool = []
    for entry in pool:
        entry_hits = []
        for item in all_hits:
            matching_evidence = [
                evidence for evidence in item.get("preference_evidence", [])
                if normalized(evidence.get("source_company")) == normalized(entry.get("company"))
                and normalized(evidence.get("source_job_title")) == normalized(entry.get("job_title"))
            ]
            if matching_evidence:
                hit = compact_hit(item, jobs.get(item.get("job_id"), {}))
                hit["matches"] = [
                    {
                        "matched_role": evidence.get("matched_role"),
                        "match_type": evidence.get("match_type"),
                        "match_label": MATCH_LABELS.get(evidence.get("match_type"), evidence.get("match_type")),
                        "score": evidence.get("score", 0),
                    }
                    for evidence in matching_evidence
                ]
                entry_hits.append(hit)
        search_roles = unique_strings([entry.get("job_title")] + list(entry.get("related_roles", [])))
        compact_pool.append({
            "company": entry.get("company", ""),
            "job_title": entry.get("job_title", ""),
            "job_id": entry.get("job_id"),
            "job_number": entry.get("job_number") or jobs.get(str(entry.get("job_id") or ""), {}).get("job_number"),
            "url": entry.get("url", ""),
            "location": entry.get("location", ""),
            "interaction_type": entry.get("interaction_type", ""),
            "priority": entry.get("priority", "normal"),
            "role_family": entry.get("role_family", ""),
            "related_roles": entry.get("related_roles", []),
            "related_keywords": entry.get("related_keywords", []),
            "source": entry.get("source", ""),
            "note": entry.get("note", ""),
            "added_at": entry.get("added_at", ""),
            "search_roles": search_roles,
            "new_search_roles": [role for role in search_roles if normalized(role) not in target_roles],
            "hit_count": len(entry_hits),
            "above_threshold_count": sum(bool(hit["recommended"]) for hit in entry_hits),
            "hits": entry_hits,
        })

    queue_counts = Counter(entry.get("roleSource", "unknown") for entry in plan.get("searchQueue", []))
    unique_pool_roles = {
        normalized(role)
        for entry in pool
        for role in [entry.get("job_title")] + list(entry.get("related_roles", []))
        if normalized(role)
    }
    actual_pool_directions = {normalized(entry.get("query")) for entry in pool_queue}
    config = profile.get("related_role_scoring", {})
    return compact_pool, {
        "poolCount": len(pool),
        "screenedCount": sum(bool(item.get("eligible")) for item in recommendations),
        "hitCount": len(all_hits),
        "aboveThresholdCount": sum(bool(item.get("recommended")) for item in all_hits),
        "hitTypeJobCounts": {key: len(value) for key, value in hit_type_jobs.items()},
        "hitTypeLabels": MATCH_LABELS,
        "queueCounts": dict(queue_counts),
        "configuredPoolDirectionCount": len(unique_pool_roles),
        "overlappingTargetDirectionCount": len(unique_pool_roles & target_roles),
        "actualAddedDirectionCount": len(actual_pool_directions),
        "actualAddedDirections": [entry.get("query") for entry in pool_queue],
        "rules": {
            "enabled": bool(config.get("enabled", True)),
            "max_bonus": config.get("max_bonus", 10),
            "source_job_exact": config.get("source_job_exact", 10),
            "related_role_exact": config.get("related_role_exact", 6),
            "related_role_synonym": config.get("related_role_synonym", 4),
            "scope": "仅匹配候选岗位标题；公司、HR 和关联关键词本身不加分",
            "discovery": "偏好池不参与候选发现；候选仅来自 Profile 目标岗位和账号全部期望岗位纯推荐",
            "display": "所有通过硬条件初筛的岗位均按总分降序显示，分数线不再截断列表",
        },
        "hits": [compact_hit(item, jobs.get(item.get("job_id"), {})) for item in all_hits],
    }


def compact_account_jobs(account, pool):
    def compact(job):
        return {
            "job_id": job.get("job_id"),
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "hr_name": job.get("hr_name", ""),
            "location": job.get("location", ""),
            "salary": job.get("salary", ""),
            "experience": job.get("experience", ""),
            "education": job.get("education", ""),
            "url": job.get("url", ""),
            "status_evidence": job.get("status_evidence", ""),
            "applied": job.get("applied"),
            "collected": job.get("collected"),
            "in_preference_pool": any(same_pool_job(entry, job) for entry in pool),
        }

    applied = [compact(job) for job in account.get("applied", []) if isinstance(job, dict)]
    favorites = [compact(job) for job in account.get("favorites", []) if isinstance(job, dict)]
    return {
        "source": account.get("source", "BOSS 个人中心"),
        "status": account.get("status", "idle"),
        "message": account.get("message", ""),
        "syncedAt": account.get("syncedAt"),
        "appliedCount": len(applied),
        "favoritesCount": len(favorites),
        "applied": applied,
        "favorites": favorites,
    }


def run(ctx):
    payload = (ctx.get("input") if isinstance(ctx, dict) else getattr(ctx, "input", None)) or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("输入必须是 JSON 对象")

    workspace = Path(payload.get("workspacePath") or Path(__file__).resolve().parents[1])
    if (workspace / "boss-career-assistant").is_dir():
        workspace = workspace / "boss-career-assistant"
    data_dir = workspace / "boss-career-data"
    profile_path = data_dir / "profile.json"
    plan_path = data_dir / "discovery-plan.json"
    recommendations_path = data_dir / "recommendations.json"
    jobs_path = data_dir / "jobs.json"
    account_path = data_dir / "account-jobs.json"
    mobile_path = data_dir / "mobile-channel.json"
    archive_path = data_dir / "recommendation-archive.json"
    helper = workspace / "plugin" / "skills" / "boss-career-assistant" / "scripts" / "assistant_data.py"
    archive_helper = helper.with_name("recommendation_archive.py")

    for required in (profile_path, jobs_path, helper, archive_helper):
        if not required.exists():
            raise FileNotFoundError(f"缺少必要文件：{required}")

    operation = payload.get("operation", "refresh")
    if operation not in {"refresh", "sync_account", "save_settings", "save_schedule", "add_preference", "remove_preference", "set_stage", "exclude_recommendation", "restore_recommendation"}:
        raise ValueError("不支持的操作")

    account = read_json(account_path) if account_path.exists() else {"applied": [], "favorites": [], "status": "idle", "syncedAt": None}
    mobile = read_json(mobile_path) if mobile_path.exists() else {"channel": "mobile_app", "status": "waiting_for_device", "readOnly": True}
    profile = read_json(profile_path)
    preference_action = None
    recommendation_action = None
    stage_action = None
    if operation == "set_stage":
        completed = subprocess.run([
            sys.executable, str(archive_helper), "set-stage", "--workspace", str(workspace),
            "--job-id", str(payload.get("job_id") or ""), "--stage", str(payload.get("stage") or ""),
            "--evidence", str(payload.get("evidence") or "用户在看板手动确认"),
        ], cwd=str(workspace), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        if completed.returncode != 0:
            raise RuntimeError(f"更新推进阶段失败：{(completed.stderr or completed.stdout)[-2000:]}")
        stage_action = json.loads(completed.stdout)
    elif operation == "save_schedule":
        schedule_time = payload.get("schedule_time")
        if not isinstance(schedule_time, str) or len(schedule_time) != 5 or schedule_time[2] != ":":
            raise ValueError("每日同步时间必须使用 HH:MM 格式")
        try:
            datetime.strptime(schedule_time, "%H:%M")
        except ValueError as error:
            raise ValueError("每日同步时间必须是有效的 24 小时制时间") from error
        profile["daily_sync_time"] = schedule_time
        write_json_atomic(profile_path, profile)
        profile = read_json(profile_path)
    elif operation == "save_settings":
        for field in LIST_FIELDS:
            if field in payload:
                profile[field] = clean_list(payload[field], field)
        if "remote_only" in payload:
            profile["remote_only"] = bool(payload["remote_only"])
        if "min_salary_k" in payload:
            profile["min_salary_k"] = bounded_number(payload["min_salary_k"], "min_salary_k", 0, 999, True)
        if "snapshot_retention_days" in payload:
            retention_days = bounded_number(payload["snapshot_retention_days"], "snapshot_retention_days", 1, 365)
            if not float(retention_days).is_integer():
                raise ValueError("snapshot_retention_days 必须是 1–365 的整数天数")
            profile["snapshot_retention_days"] = int(retention_days)
        if "minimum_score" in payload:
            minimum_score = bounded_number(payload["minimum_score"], "minimum_score", 0)
            auto_favorite = dict(profile.get("auto_favorite", {}))
            auto_favorite["minimum_score"] = minimum_score
            profile["auto_favorite"] = auto_favorite
        if "related_role_scoring" in payload:
            incoming = payload["related_role_scoring"]
            if not isinstance(incoming, dict):
                raise ValueError("related_role_scoring 必须是对象")
            related = dict(profile.get("related_role_scoring", {}))
            if "enabled" in incoming:
                related["enabled"] = bool(incoming["enabled"])
            for field in WEIGHT_FIELDS:
                if field in incoming:
                    related[field] = bounded_number(incoming[field], field, 0, 20)
            profile["related_role_scoring"] = related
        if not profile.get("target_roles"):
            raise ValueError("岗位方向不能为空")
        write_json_atomic(profile_path, profile)
        profile = read_json(profile_path)
    elif operation in {"add_preference", "remove_preference"}:
        job_id = str(payload.get("job_id") or "").strip()
        company = str(payload.get("company") or "").strip()
        job_title = str(payload.get("job_title") or "").strip()
        if operation == "add_preference" and not job_id:
            raise ValueError("加入偏好池必须提供 job_id")
        if operation == "remove_preference" and not job_id and not (company and job_title):
            raise ValueError("移出偏好池必须提供 job_id，或公司和岗位名称")

        job_list = read_json(jobs_path)
        jobs_by_id = {str(job.get("job_id") or ""): job for job in job_list}
        if operation == "add_preference":
            job = jobs_by_id.get(job_id)
            if not job:
                job = next(
                    (candidate for key in ("applied", "favorites") for candidate in account.get(key, [])
                     if str(candidate.get("job_id") or "") == job_id),
                    None,
                )
            if not job:
                raise ValueError("找不到要加入偏好池的岗位")
            scored_items = read_json(recommendations_path)
            scored = next((item for item in scored_items if str(item.get("job_id") or "") == job_id), {})
            added = add_to_preference_pool(profile, job, scored)
            preference_action = {"status": "added" if added else "exists", "job_id": job_id, "title": job.get("title", "")}
            if added:
                write_json_atomic(profile_path, profile)
                profile = read_json(profile_path)
        else:
            pool = list(profile.get("preferred_job_pool", []))
            remove_index = next(
                (index for index, entry in enumerate(pool) if isinstance(entry, dict) and (
                    (job_id and str(entry.get("job_id") or "") == job_id)
                    or (company and job_title and normalized(entry.get("company")) == normalized(company)
                        and normalized(entry.get("job_title")) == normalized(job_title))
                )),
                None,
            )
            if remove_index is None:
                preference_action = {"status": "missing", "job_id": job_id, "title": job_title or job_id}
            else:
                removed = pool.pop(remove_index)
                profile["preferred_job_pool"] = pool
                write_json_atomic(profile_path, profile)
                profile = read_json(profile_path)
                preference_action = {"status": "removed", "job_id": removed.get("job_id"), "title": removed.get("job_title", "")}
    elif operation in {"exclude_recommendation", "restore_recommendation"}:
        job_id = str(payload.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("移出或恢复推荐必须提供真实 job_id")
        exclusions = load_recommendation_exclusions(helper)
        job_list = read_json(jobs_path)
        job = next((item for item in job_list if str(item.get("job_id") or "") == job_id), None)
        scored_items = read_json(recommendations_path) if recommendations_path.exists() else []
        scored = next((item for item in scored_items if str(item.get("job_id") or "") == job_id), None)
        archived = read_json(archive_path) if archive_path.exists() else {"jobs": []}
        archived_job = next((item for item in archived.get("jobs", []) if str(item.get("job_id") or "") == job_id), None)
        existing = exclusions.exclusion_for(profile, job_id)
        known_job = {**(archived_job or {}), **(scored or {}), **(job or {}), **(existing or {}), "job_id": job_id}
        if operation == "exclude_recommendation" and not (job or scored or archived_job):
            raise ValueError("找不到要移出推荐池的真实岗位")
        excluded = operation == "exclude_recommendation"
        changed_at = datetime.now().astimezone().isoformat(timespec="seconds")
        entry, status = exclusions.set_exclusion(
            profile,
            known_job,
            excluded,
            changed_at,
            str(payload.get("reason") or "用户在看板手动移出推荐池"),
        )
        invalidation = None
        if status in {"excluded", "restored"}:
            write_json_atomic(profile_path, profile)
            profile = read_json(profile_path)
        if excluded:
            # 先让已存在的待执行队列失效，再重算推荐；失败时也不会遗留 ready 项。
            invalidation = exclusions.invalidate_pending_queues(data_dir, job_id, known_job, changed_at)
        recommendation_action = {
            "status": status,
            "job_id": job_id,
            "title": entry.get("title") or known_job.get("title") or job_id,
            "company": entry.get("company") or known_job.get("company") or "",
            "queueInvalidation": invalidation,
        }

    run_helper(helper, workspace, "discovery")
    run_helper(helper, workspace, "score")

    plan = read_json(plan_path)
    recommendations = read_json(recommendations_path)
    jobs = {job["job_id"]: job for job in read_json(jobs_path)}
    archive = read_json(archive_path) if archive_path.exists() else {"jobs": [], "stageDistribution": {}}
    archive_records = {str(item.get("job_id")): item for item in archive.get("jobs", [])}
    settings = current_settings(profile)
    screened = sorted(
        (item for item in recommendations if item.get("eligible") and not item.get("recommendation_excluded")),
        key=lambda item: (item.get("semantic_status") == "complete", item.get("score", 0)),
        reverse=True,
    )
    pool = [entry for entry in profile.get("preferred_job_pool", []) if isinstance(entry, dict)]
    compact_recommendations = []
    for item in screened:
        job = jobs.get(item["job_id"], {})
        channel = item.get("channel") or job.get("channel") or "pc_web"
        archived = archive_records.get(str(item["job_id"]), {})
        channel_state = (archived.get("channel_states") or {}).get(channel, {})
        compact_recommendations.append({
            "job_id": item["job_id"],
            "job_number": archived.get("job_number") or item.get("job_number") or job.get("job_number"),
            "title": item.get("title", ""),
            "company": item.get("company", ""),
            "url": item.get("url", ""),
            "location": job.get("location", ""),
            "channel": channel,
            "channels": item.get("channels") or job.get("channels") or [job.get("channel") or "pc_web"],
            "source": item.get("source") or job.get("source") or "boss_pc_web",
            "sources": item.get("sources") or job.get("sources") or [job.get("source") or "boss_pc_web"],
            "queries": item.get("queries") or job.get("queries") or [],
            "expected_job": item.get("expected_job") or job.get("expected_job"),
            "rule_score": item.get("rule_score", 0),
            "semantic_score": item.get("semantic_score", 0),
            "base_score": item.get("base_score", 0),
            "weighted_score_components": item.get("weighted_score_components", {}),
            "scoring_weights": item.get("scoring_weights", {}),
            "score_before_gap_penalty": item.get("score_before_gap_penalty"),
            "gap_penalty": item.get("gap_penalty"),
            "gap_penalty_raw": item.get("gap_penalty_raw"),
            "gap_penalty_cap": item.get("gap_penalty_cap"),
            "gap_penalty_details": item.get("gap_penalty_details"),
            "related_role_bonus": item.get("related_role_bonus", 0),
            "large_company_bonus": item.get("large_company_bonus", 0),
            "large_company_evidence": item.get("large_company_evidence", []),
            "score": item.get("score", 0),
            "recommended": bool(item.get("recommended")),
            "semantic_status": item.get("semantic_status", "missing"),
            "summary": item.get("semantic_analysis", {}).get("summary", "") if item.get("semantic_analysis") else "尚未完成语义评估；当前仅展示规则初筛结果。",
            "evidence": item.get("semantic_analysis", {}).get("evidence", []) if item.get("semantic_analysis") else [],
            "gaps": item.get("semantic_analysis", {}).get("gaps", []) if item.get("semantic_analysis") else [],
            "preference_evidence": item.get("preference_evidence", []),
            "in_preference_pool": any(same_pool_job(entry, job) for entry in pool),
            "stage": archived.get("stage") or "未推进",
            "stage_updated_at": archived.get("stage_updated_at"),
            "stage_evidence": archived.get("stage_evidence") or [],
            "stage_source": archived.get("stage_source") or "automatic",
            "first_recommended_at": archived.get("first_recommended_at"),
            "last_recommended_at": archived.get("last_recommended_at"),
            "recommendation_count": archived.get("recommendation_count") or 0,
            "channel_recommendation_count": channel_state.get("recommendation_count") or 0,
            "resume_outputs": (archived.get("resume_outputs") or {}).get(channel) or channel_state.get("resume_outputs") or {},
        })

    preference_pool, preference_strategy = preference_analytics(profile, plan, recommendations, jobs)
    account_jobs = compact_account_jobs(account, pool)
    threshold = settings["minimum_score"]
    recommended_count = sum(bool(item.get("recommended")) for item in recommendations)
    exclusion_records = profile.get("recommendation_exclusions", [])
    if not isinstance(exclusion_records, list):
        raise ValueError("recommendation_exclusions 必须是数组")
    excluded_recommendations = sorted(
        [{
            "job_id": str(item.get("job_id") or ""),
            "job_number": archive_records.get(str(item.get("job_id") or ""), {}).get("job_number"),
            "title": item.get("title", ""),
            "company": item.get("company", ""),
            "excluded_at": item.get("excluded_at", ""),
            "reason": item.get("reason", ""),
        } for item in exclusion_records if isinstance(item, dict) and str(item.get("job_id") or "").strip()],
        key=lambda item: item["excluded_at"],
        reverse=True,
    )
    if recommendation_action:
        action_texts = {
            "excluded": "已移出推荐池",
            "exists": "该岗位已在推荐排除列表",
            "restored": "已恢复推荐资格",
            "missing": "该岗位不在推荐排除列表",
        }
        action_text = action_texts[recommendation_action["status"]]
        if recommendation_action["status"] in {"excluded", "exists"}:
            summary = f"{action_text}：{recommendation_action['title']}；历史档案和已有简历保留，待执行简历与沟通队列已失效。"
        else:
            summary = f"{action_text}：{recommendation_action['title']}；后续建队将按真实评分、阶段与证据重新判断。"
    elif preference_action:
        action_texts = {
            "added": "已加入偏好池",
            "exists": "该岗位已在偏好池",
            "removed": "已移出偏好池",
            "missing": "该岗位不在偏好池",
        }
        action_text = action_texts[preference_action["status"]]
        summary = f"{action_text}：{preference_action['title']}；当前 {len(compact_recommendations)} 个初筛岗位、{preference_strategy['hitCount']} 个偏好池命中。"
    elif stage_action:
        summary = f"已将岗位 {stage_action['job_id']} 更新为“{stage_action['stage']}”；阶段证据已保存，后续同步不会降级手动待回复／已回复。"
    else:
        action_texts = {
            "save_settings": "已保存设置并刷新",
            "save_schedule": f"已保存每日同步时间 {settings['daily_sync_time']}（Europe/London），任务启用状态不变",
            "sync_account": "已同步账号岗位并刷新",
            "refresh": "已刷新当前配置",
        }
        action_text = action_texts[operation]
        summary = f"{action_text}：{len(compact_recommendations)} 个初筛岗位按总分排序，{recommended_count} 个达到 {threshold} 分线；偏好池命中 {preference_strategy['hitCount']} 个。"
    weekly_cleanup_path = data_dir / "weekly-recommendation-cleanup-report.json"
    weekly_cleanup_report = read_json(weekly_cleanup_path) if weekly_cleanup_path.exists() else {}
    weekly_cleanup = {
        "schedule": "每周日 14:17",
        "timezone": "Asia/Shanghai",
        "firstApplyAt": weekly_cleanup_report.get("firstApplyAt") or "2026-12-13T12:00:00+08:00",
        "nextEligibleAt": weekly_cleanup_report.get("nextEligibleAt"),
        "status": weekly_cleanup_report.get("status") or "not_run",
        "summary": weekly_cleanup_report.get("summary") or "尚未运行；首次允许清理时间为 2026-12-13 下午。",
        "generatedAt": weekly_cleanup_report.get("generatedAt"),
        "dryRun": weekly_cleanup_report.get("dryRun"),
        "exchangeCount": weekly_cleanup_report.get("exchangeCount", 0),
        "preferenceAddedCount": weekly_cleanup_report.get("preferenceAddedCount", 0),
        "historyAddedCount": weekly_cleanup_report.get("historyAddedCount", 0),
        "retainedCount": weekly_cleanup_report.get("retainedCount", 0),
        "removedCount": weekly_cleanup_report.get("removedCount", 0),
        "error": weekly_cleanup_report.get("error"),
        "reportPath": str(weekly_cleanup_path),
    }
    artifact = {
        "summary": summary,
        "savedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "weeklyCleanup": weekly_cleanup,
        "settings": settings,
        "discovery": {
            "roleCount": plan.get("roleCount", len(settings["target_roles"])),
            "totalSearches": plan.get("totalSearches", 0),
            "nextSearchOffset": plan.get("nextSearchOffset", 0),
            "hasMore": plan.get("hasMore", False),
            "locationScope": plan.get("locationScope", "nationwide"),
            "cityFilterAtSearch": plan.get("cityFilterAtSearch", False),
            "searchQueue": plan.get("searchQueue", []),
        },
        "scoring": {
            "count": len(recommendations),
            "displayCount": len(compact_recommendations),
            "recommendedCount": recommended_count,
            "semanticCompleteCount": sum(item.get("semantic_status") == "complete" for item in recommendations),
            "minimumScore": threshold,
            "autoFavoriteEnabled": bool(profile.get("auto_favorite", {}).get("enabled", False)),
        },
        "recommendationArchive": {
            "totalCount": archive.get("totalCount", len(archive.get("jobs", []))),
            "stageDistribution": archive.get("stageDistribution", {}),
            "channelDistribution": archive.get("channelDistribution", {}),
            "updatedAt": archive.get("updatedAt"),
            "stages": archive.get("stages", ["未推进", "已制作简历", "已投递简历", "待回复", "已回复"]),
            "persistence": "按真实 job_id 累积；新推荐只追加或更新，旧岗位不因本轮缺席而删除",
        },
        "recommendations": compact_recommendations,
        "channels": {
            "pcWeb": {"channel": "pc_web", "status": "available", "jobCount": sum("pc_web" in (job.get("channels") or [job.get("channel") or "pc_web"]) for job in jobs.values())},
            "mobileApp": {
                "channel": "mobile_app",
                "status": mobile.get("status", "waiting_for_device"),
                "enabled": bool(mobile.get("enabled", True)),
                "readOnly": True,
                "lastCheckedAt": mobile.get("lastCheckedAt"),
                "lastCaptureAt": mobile.get("lastCaptureAt"),
                "lastImportAt": mobile.get("lastImportAt"),
                "lastImportCount": mobile.get("lastImportCount", 0),
                "jobCount": sum("mobile_app" in (job.get("channels") or []) for job in jobs.values()),
                "message": mobile.get("lastError") or "手机 App 与 PC Web 按真实岗位 ID 合并，来源不额外加分。",
            },
        },
        "preferencePool": preference_pool,
        "preferenceStrategy": preference_strategy,
        "preferenceAction": preference_action,
        "excludedRecommendations": excluded_recommendations,
        "recommendationAction": recommendation_action,
        "stageAction": stage_action,
        "accountJobs": account_jobs,
        "notes": [
            "岗位列表不按分数线过滤；通过硬条件初筛且未移出推荐池的岗位按新版总分降序显示，未完成语义评估的排在后面。",
            "移出推荐池只终止后续简历与沟通，保留历史档案、已有简历和发送证据；可在偏好与设置中恢复。",
            "推荐档案累计保留旧岗位；本地 DOCX 对应“已制作简历”，真实投递证据对应“已投递简历”。",
            "待回复／已回复只由明确证据或手动确认设置，不从“仅沟通／有交换”推断；手动回复阶段不会被同步降级。",
            "偏好池只按岗位标题关系加权；公司、HR 和关联关键词本身不加分。",
            "加入或移出偏好池仅修改本地 Profile，不改变 BOSS 已投递或收藏状态，也不会自动投递或发消息。",
        ],
    }
    return {"artifact": artifact}



if __name__ == "__main__":
    payload = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {"operation": "refresh"}
    output = run({"input": payload})
    if len(sys.argv) > 2:
        output_path = Path(sys.argv[2])
        output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        print(str(output_path))
    else:
        print(json.dumps(output, ensure_ascii=False))
