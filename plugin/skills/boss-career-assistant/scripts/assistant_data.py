#!/usr/bin/env python3
"""BOSS 求职助手：本地资料、画像抓取计划与可解释岗位评分。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

DATA_DIR_NAME = "boss-career-data"
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"
ROUTING_SPEC = importlib.util.spec_from_file_location("resume_routing", Path(__file__).resolve().with_name("resume_routing.py"))
RESUME_ROUTING = importlib.util.module_from_spec(ROUTING_SPEC)
ROUTING_SPEC.loader.exec_module(RESUME_ROUTING)
GAP_SCORING_SPEC = importlib.util.spec_from_file_location("gap_scoring", Path(__file__).resolve().with_name("gap_scoring.py"))
GAP_SCORING = importlib.util.module_from_spec(GAP_SCORING_SPEC)
GAP_SCORING_SPEC.loader.exec_module(GAP_SCORING)
RECOMMENDATION_EXCLUSIONS_SPEC = importlib.util.spec_from_file_location("recommendation_exclusions", Path(__file__).resolve().with_name("recommendation_exclusions.py"))
RECOMMENDATION_EXCLUSIONS = importlib.util.module_from_spec(RECOMMENDATION_EXCLUSIONS_SPEC)
RECOMMENDATION_EXCLUSIONS_SPEC.loader.exec_module(RECOMMENDATION_EXCLUSIONS)

# 同义词只扩展识别，不代表用户掌握了 JD 中出现、但简历未证实的技能。
TERM_ALIASES: dict[str, list[str]] = {
    "Unity": ["Unity3D", "U3D", "Unity 引擎"],
    "Unreal": ["Unreal Engine", "虚幻引擎", "虚幻", "UE", "UE4", "UE5"],
    "UE5": ["UE 5", "Unreal Engine 5", "虚幻5"],
    "UE 蓝图": ["蓝图", "Blueprint", "可视化脚本"],
    "交互设计": ["交互原型", "交互方案", "交互体验", "UX", "用户体验设计"],
    "关卡设计": ["关卡策划", "关卡机制", "副本设计", "箱庭关卡"],
    "系统架构": ["系统策划", "游戏系统架构", "系统设计", "玩法系统"],
    "项目管理": ["项目推进", "版本规划", "需求拆解", "项目协作", "敏捷式流程"],
    "游戏策划": ["游戏设计", "玩法策划", "游戏制作", "游戏策划实习生"],
    "关卡策划": ["关卡设计", "副本策划", "副本设计"],
    "系统策划": ["系统设计", "玩法策划", "游戏系统"],
    "技术策划": ["技术设计", "Technical Designer", "Gameplay Designer"],
    "技术美术": ["TA", "Technical Artist"],
    "3D内容生产": ["3D内容制作", "AI 3D内容生产", "3D资产生产", "三维内容生产"],
    "AI数据策略": ["数据策略产品经理", "通用数据策略产品经理", "模型数据策略", "模型评测"],
    "XR 交互": ["扩展现实交互", "XR 交互设计", "空间交互"],
    "VR 交互": ["虚拟现实交互", "VR 交互设计"],
    "Dataset Engineer": ["数据集工程师", "数据工程师", "Dataset Engineering"],
    "3D 数据": ["三维数据", "3D 数据集"],
    "AI 数据": ["人工智能数据", "训练数据"],
    "数据管线": ["数据管道", "Data Pipeline"],
    "内容工程": ["内容生产管线", "Content Engineering"],
    "原型验证": ["交互原型", "原型开发", "可玩原型", "原型验证"],
    "用户测试": ["试玩测试", "可用性测试"],
    "AI": ["人工智能", "大模型", "AI Agent", "AI Coding"],
    "XR": ["扩展现实", "空间计算"],
    "VR": ["虚拟现实"],
    "AR": ["增强现实"],
    "动捕": ["动作捕捉", "Motion Capture"],
    "数字人": ["虚拟人", "Digital Human"],
    "严肃游戏": ["Serious Game", "功能游戏"],
}


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(f"缺少文件：{path}")
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def save_json(path: Path, value: Any) -> None:
    """先完整写入同目录临时文件，再原子替换，避免中断留下半个 JSON。"""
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


def data_root(workspace: Path) -> Path:
    return workspace.expanduser().resolve() / DATA_DIR_NAME


def init_data(workspace: Path) -> dict[str, Any]:
    root = data_root(workspace)
    root.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    preserved: list[str] = []
    for source in sorted(TEMPLATE_DIR.rglob("*")):
        if not source.is_file():
            continue
        target = root / source.relative_to(TEMPLATE_DIR)
        if target.exists():
            preserved.append(str(target))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        created.append(str(target))
    (root / "outputs").mkdir(exist_ok=True)
    (root / "cache").mkdir(exist_ok=True)
    return {
        "ok": True,
        "dataRoot": str(root),
        "created": created,
        "preserved": preserved,
        "note": "真实简历和账号数据只保存在此本地目录，不写入插件包。",
    }


def status(workspace: Path) -> dict[str, Any]:
    root = data_root(workspace)
    profile = load_json(root / "profile.json", {})
    history = load_json(root / "chat-history.json", [])
    jobs = load_json(root / "jobs.json", [])
    semantic = load_json(root / "semantic-analysis.json", {})
    master = root / "resume-library" / "master.md"
    projects = root / "resume-library" / "projects.md"
    return {
        "ok": True,
        "dataRoot": str(root),
        "initialized": root.exists(),
        "masterResumePresent": master.exists() and bool(master.read_text(encoding="utf-8-sig").strip()),
        "projectLibraryPresent": projects.exists() and bool(projects.read_text(encoding="utf-8-sig").strip()),
        "targetRoleCount": len(profile.get("target_roles", [])),
        "skillCount": len(profile.get("skills", [])),
        "chatHistoryCount": len(history),
        "cachedJobCount": len(jobs),
        "semanticAssessmentCount": len(semantic),
        "preferredJobPoolCount": len(profile.get("preferred_job_pool", [])),
        "autoFavoriteEnabled": bool(profile.get("auto_favorite", {}).get("enabled", False)),
    }


def normalized(value: Any) -> str:
    """统一空白与常见标题间隔符，避免“游戏·策划”等写法漏配。"""
    return re.sub(r"[\s·•・･]+", "", str(value or "")).casefold()


def contains_term(text: str, term: Any) -> bool:
    needle = str(term or "").strip().casefold()
    if not needle:
        return False
    folded = re.sub(r"\s+", " ", str(text or "")).casefold()
    if re.fullmatch(r"[a-z0-9.+# ]+", needle):
        pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
        if re.search(pattern, folded):
            return True
    return normalized(needle) in normalized(text)


def match_terms(text: str, values: list[Any]) -> dict[str, list[str]]:
    exact: list[str] = []
    synonyms: list[str] = []
    for value in values:
        label = str(value)
        if contains_term(text, label):
            exact.append(label)
            continue
        aliases = TERM_ALIASES.get(label, [])
        if any(contains_term(text, alias) for alias in aliases):
            synonyms.append(label)
    return {"exact": exact, "synonyms": synonyms}


def contains_any(text: str, values: list[Any]) -> list[str]:
    return [str(value) for value in values if contains_term(text, value)]


def salary_range(value: Any) -> tuple[float, float] | None:
    if value is None:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*[-~—–]\s*(\d+(?:\.\d+)?)\s*[kK]", str(value))
    if not match:
        return None
    low, high = float(match.group(1)), float(match.group(2))
    return min(low, high), max(low, high)


def is_internship_job(job: dict[str, Any]) -> bool:
    """只按岗位标题识别实习岗，避免 JD 中“实习生优先”等字样误豁免正式岗位。"""
    title = str(job.get("title") or "")
    return "实习" in title or re.search(r"(?<![a-z])intern(?:ship)?(?![a-z])", title, re.IGNORECASE) is not None


def non_intern_salary_violation(job: dict[str, Any], profile: dict[str, Any]) -> str | None:
    """非实习岗薪资上限低于配置值时返回可解释原因；未知薪资不做推断。"""
    config = profile.get("salary_policy", {}) or {}
    if not isinstance(config, dict):
        raise ValueError("salary_policy 必须是 JSON 对象")
    threshold = config.get("non_intern_min_salary_k")
    if threshold is None:
        return None
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0 <= threshold < float("inf"):
        raise ValueError("salary_policy.non_intern_min_salary_k 必须是非负有限数字或 null")
    if is_internship_job(job):
        return None
    salary = salary_range(job.get("salary"))
    if salary is not None and salary[1] < float(threshold):
        return f"非实习岗位薪资上限 {salary[1]:g}K 低于 {float(threshold):g}K 投递下限"
    return None


def discovery_signals(job: dict[str, Any], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """历史只说明画像来源，不参与岗位分数。"""
    company = normalized(job.get("company"))
    hr_name = normalized(job.get("hr_name"))
    signals: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in history:
        same_company = company and normalized(item.get("company")) == company
        same_hr = same_company and hr_name and normalized(item.get("hr_name")) == hr_name
        if not same_company:
            continue
        key = (str(item.get("company")), str(item.get("hr_name")) if same_hr else "", str(item.get("interaction_type")))
        if key in seen:
            continue
        seen.add(key)
        signals.append({
            "scope": "hr" if same_hr else "company",
            "interaction_type": item.get("interaction_type"),
            "company": item.get("company"),
            "hr_name": item.get("hr_name") if same_hr else None,
            "job_title": item.get("job_title"),
            "updated_at": item.get("updated_at"),
            "used_for": "原始互动画像来源；不直接计分，也不改变 BOSS 推送范围",
        })
    return signals


def related_role_weighting(title: str, profile: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    """只按偏好池中的岗位方向加权，不按公司或 HR 同名加分。"""
    config = profile.get("related_role_scoring", {})
    if config.get("enabled", True) is False:
        return 0.0, []
    maximum = float(config.get("max_bonus", 6))
    source_exact_score = float(config.get("source_job_exact", 6))
    exact_score = float(config.get("related_role_exact", 4))
    synonym_score = float(config.get("related_role_synonym", 2))
    evidence: list[dict[str, Any]] = []
    raw_bonus = 0.0
    for item in profile.get("preferred_job_pool", []):
        if not isinstance(item, dict):
            continue
        source_title = str(item.get("job_title") or "").strip()
        base_evidence = {
            "source_company": item.get("company"),
            "source_job_title": source_title,
            "role_family": item.get("role_family"),
            "interaction_type": item.get("interaction_type"),
        }
        if source_title and contains_term(title, source_title):
            raw_bonus += source_exact_score
            evidence.append({**base_evidence, "matched_role": source_title, "match_type": "source_exact", "score": source_exact_score})
            continue
        matches = match_terms(title, item.get("related_roles", []))
        for match_key, match_type, score in (("exact", "exact", exact_score), ("synonyms", "synonym", synonym_score)):
            for role in matches[match_key]:
                raw_bonus += score
                evidence.append({**base_evidence, "matched_role": role, "match_type": match_type, "score": score})
    bonus = round(min(maximum, raw_bonus), 2)
    return bonus, evidence


def company_name_matches(company: str, preferred: Any) -> bool:
    """匹配公司全称与 Profile 中的常用简称，不把公司匹配当作简历能力证据。"""
    actual = normalized(company)
    target = normalized(preferred)
    if not actual or not target:
        return False
    if actual in target or target in actual:
        return True
    short_name = re.split(r"[\s/·|｜]+", str(preferred).strip(), maxsplit=1)[0]
    return len(normalized(short_name)) >= 2 and contains_term(company, short_name)


def large_company_weighting(
    company: str,
    profile: dict[str, Any],
    semantic_complete: bool,
) -> tuple[float, list[dict[str, Any]]]:
    """大厂／意向公司只在完整 JD 与语义评估阶段加权。"""
    if not semantic_complete:
        return 0.0, []
    config = profile.get("large_company_scoring", {})
    if config.get("enabled", True) is False:
        return 0.0, []
    bonus_value = float(config.get("bonus", 3))
    maximum = float(config.get("max_bonus", bonus_value))
    evidence: list[dict[str, Any]] = []
    raw_bonus = 0.0
    for preferred in profile.get("preferred_companies", []):
        if not company_name_matches(company, preferred):
            continue
        raw_bonus += bonus_value
        evidence.append({
            "company": company,
            "matched_preferred_company": str(preferred),
            "match_type": "exact" if normalized(company) == normalized(preferred) else "name_alias",
            "score": bonus_value,
            "used_for": "完整 JD 审核阶段的公司偏好加权，不代表岗位能力适配",
        })
    return round(min(maximum, raw_bonus), 2), evidence


DEFAULT_SCORING_WEIGHTS: dict[str, float] = {
    "role": 15,
    "skills": 25,
    "keywords": 5,
    "location": 5,
    "responsibilities": 25,
    "domain": 15,
    "experience": 10,
}
SCORING_COMPONENT_MAXIMA: dict[str, float] = {
    "role": 20,
    "skills": 20,
    "keywords": 10,
    "location": 10,
    "responsibilities": 20,
    "domain": 10,
    "experience": 10,
}


def scoring_weights(profile: dict[str, Any]) -> dict[str, float]:
    """校验并返回基础分权重；原始规则和语义分仍单独保留。"""
    configured = profile.get("scoring_weights", DEFAULT_SCORING_WEIGHTS)
    if not isinstance(configured, dict):
        raise ValueError("scoring_weights 必须是 JSON 对象")
    unknown = set(configured) - set(SCORING_COMPONENT_MAXIMA)
    if unknown:
        raise ValueError("scoring_weights 包含未知评分项：" + "、".join(sorted(unknown)))
    weights: dict[str, float] = {}
    for key in SCORING_COMPONENT_MAXIMA:
        value = configured.get(key, DEFAULT_SCORING_WEIGHTS[key])
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"scoring_weights.{key} 必须是非负数字")
        weight = float(value)
        if not 0 <= weight < float("inf"):
            raise ValueError(f"scoring_weights.{key} 必须是非负有限数字")
        weights[key] = weight
    if abs(sum(weights.values()) - 100) > 1e-6:
        raise ValueError("scoring_weights 七项权重合计必须为 100")
    return weights


def semantic_number(assessment: dict[str, Any], key: str, maximum: float) -> float:
    try:
        value = float(assessment.get(key, 0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"语义评估 {key} 必须是数字") from exc
    if not 0 <= value <= maximum:
        raise ValueError(f"语义评估 {key} 必须在 0–{maximum:g} 之间")
    return value


def score_job(
    job: dict[str, Any],
    profile: dict[str, Any],
    history: list[dict[str, Any]],
    assessment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    title = str(job.get("title") or "")
    company = str(job.get("company") or "")
    description = str(job.get("description") or "")
    location = str(job.get("location") or "")
    full_text = "\n".join((title, company, description, location))
    exclusions = contains_any(full_text, profile.get("excluded_keywords", []))
    company_exclusions = contains_any(company, profile.get("excluded_companies", []))
    ineligible_reasons: list[str] = []
    if exclusions:
        ineligible_reasons.append("命中排除关键词：" + "、".join(exclusions))
    if company_exclusions:
        ineligible_reasons.append("命中排除公司：" + "、".join(company_exclusions))
    if profile.get("remote_only") and not contains_any(location + "\n" + description, ["远程", "居家", "remote"]):
        ineligible_reasons.append("仅接受远程岗位，但岗位未明确支持远程")
    desired_salary = profile.get("min_salary_k")
    salary = salary_range(job.get("salary"))
    if desired_salary is not None and salary is not None and salary[1] < float(desired_salary):
        ineligible_reasons.append("岗位薪资上限低于最低要求")
    salary_policy_reason = non_intern_salary_violation(job, profile)
    if salary_policy_reason:
        ineligible_reasons.append(salary_policy_reason)

    role_matches = match_terms(title, profile.get("target_roles", []))
    skill_matches = match_terms(title + "\n" + description, profile.get("skills", []))
    keyword_matches = match_terms(title + "\n" + description, profile.get("target_keywords", []))
    preferred_locations = contains_any(location, profile.get("preferred_locations", []))
    acceptable_locations = contains_any(location, profile.get("acceptable_locations", []))

    # 通用 JD 关键词不应自动成为岗位方向；未配置时沿用旧行为，保证既有 Profile 分数稳定。
    title_keywords = profile.get("target_title_keywords", profile.get("target_keywords", []))
    title_keyword_matches = match_terms(title, title_keywords)
    if role_matches["exact"]:
        role_score = 20.0
    elif role_matches["synonyms"]:
        role_score = 16.0
    elif title_keyword_matches["exact"]:
        role_score = 10.0
    elif title_keyword_matches["synonyms"]:
        role_score = 8.0
    else:
        role_score = 0.0
    lexical_skill_score = min(20.0, 4.0 * len(skill_matches["exact"]) + 3.0 * len(skill_matches["synonyms"]))
    keyword_score = min(10.0, 1.5 * len(keyword_matches["exact"]) + len(keyword_matches["synonyms"]))
    location_config = profile.get("location_scoring", {})
    preferred_location_score = float(location_config.get("preferred", 10))
    acceptable_location_score = float(location_config.get("acceptable", 10))
    location_score = preferred_location_score if preferred_locations else (acceptable_location_score if acceptable_locations else 0.0)

    assessment = assessment or {}
    semantic_complete = assessment.get("status") == "complete"
    semantic_skill = semantic_number(assessment, "skill_evidence", 20) if semantic_complete else 0.0
    responsibilities = semantic_number(assessment, "responsibilities", 20) if semantic_complete else 0.0
    domain = semantic_number(assessment, "domain", 10) if semantic_complete else 0.0
    experience = semantic_number(assessment, "experience", 10) if semantic_complete else 0.0
    skill_score = max(lexical_skill_score, semantic_skill)

    rule_score = round(role_score + lexical_skill_score + keyword_score + location_score, 2)
    semantic_score = round(semantic_skill + responsibilities + domain + experience, 2)
    raw_score_components = {
        "role": role_score,
        "skills": skill_score,
        "keywords": keyword_score,
        "location": location_score,
        "responsibilities": responsibilities,
        "domain": domain,
        "experience": experience,
    }
    weights = scoring_weights(profile)
    weighted_score_components = {
        key: round(raw_score_components[key] * weights[key] / SCORING_COMPONENT_MAXIMA[key], 4)
        for key in SCORING_COMPONENT_MAXIMA
    }
    base_score = round(sum(
        raw_score_components[key] * weights[key] / SCORING_COMPONENT_MAXIMA[key]
        for key in SCORING_COMPONENT_MAXIMA
    ), 2)
    related_role_bonus, preference_evidence = related_role_weighting(title, profile)
    large_company_bonus, large_company_evidence = large_company_weighting(company, profile, semantic_complete)
    gap_result = GAP_SCORING.evaluate_gap_penalty(assessment, profile) if semantic_complete else {"penalty": 0.0, "raw_penalty": 0.0, "max_penalty": 0.0, "details": []}
    gap_penalty = gap_result["penalty"]
    score_before_gap_penalty = round(base_score + related_role_bonus + large_company_bonus, 2)
    total = round(score_before_gap_penalty - gap_penalty, 2)
    minimum = float(profile.get("auto_favorite", {}).get("minimum_score", 60))
    eligible = not ineligible_reasons
    recommendation_exclusion = RECOMMENDATION_EXCLUSIONS.exclusion_for(profile, job.get("job_id"))
    recommendation_excluded = recommendation_exclusion is not None

    reasons: list[str] = []
    if recommendation_excluded:
        reasons.append("已移出推荐池：保留历史档案，终止后续简历与沟通")
    if role_matches["exact"]:
        reasons.append("岗位名称精确匹配：" + "、".join(role_matches["exact"]))
    if role_matches["synonyms"]:
        reasons.append("岗位名称同义匹配：" + "、".join(role_matches["synonyms"]))
    if not role_matches["exact"] and not role_matches["synonyms"] and (title_keyword_matches["exact"] or title_keyword_matches["synonyms"]):
        reasons.append("岗位名称命中相关关键词：" + "、".join(title_keyword_matches["exact"] + title_keyword_matches["synonyms"]))
    if skill_matches["exact"] or skill_matches["synonyms"]:
        reasons.append("JD 技能证据：" + "、".join(skill_matches["exact"] + skill_matches["synonyms"]))
    if preferred_locations or acceptable_locations:
        reasons.append("地点符合偏好")
    if semantic_complete and assessment.get("summary"):
        reasons.append("语义适配：" + str(assessment["summary"]))
    if preference_evidence:
        reasons.append("偏好池关联岗位加权 +" + str(related_role_bonus) + "：" + "、".join(str(item["matched_role"]) for item in preference_evidence))
    if large_company_evidence:
        reasons.append("大厂／意向公司偏好加权 +" + str(large_company_bonus) + "：" + "、".join(str(item["matched_preferred_company"]) for item in large_company_evidence))
    if gap_penalty:
        severity_counts: dict[str, int] = {}
        for detail in gap_result["details"]:
            if detail["score"]:
                severity_counts[detail["severity_label"]] = severity_counts.get(detail["severity_label"], 0) + 1
        reasons.append(
            "个人资料与岗位要求缺口扣分 -" + str(gap_penalty) + "："
            + "、".join(f"{label} {count} 项" for label, count in severity_counts.items())
        )

    channels = job.get("channels") or [job.get("channel") or "pc_web"]
    sources = job.get("sources") or [job.get("source") or "boss_pc_web"]
    return {
        "job_id": job.get("job_id"),
        "title": title,
        "company": company,
        "hr_name": job.get("hr_name"),
        "url": job.get("url"),
        "channel": channels[0] if channels else "pc_web",
        "channels": channels,
        "source": sources[0] if sources else "boss_pc_web",
        "sources": sources,
        "queries": job.get("queries") or [],
        "expected_job": job.get("expected_job"),
        "location": location,
        "salary": job.get("salary"),
        "is_internship": is_internship_job(job),
        "salary_policy_violation": salary_policy_reason,
        "eligible": eligible,
        "ineligible_reasons": ineligible_reasons,
        "rule_score": rule_score,
        "semantic_score": semantic_score,
        "base_score": base_score,
        "related_role_bonus": related_role_bonus,
        "large_company_bonus": large_company_bonus,
        "score_before_gap_penalty": score_before_gap_penalty,
        "gap_penalty": gap_penalty,
        "gap_penalty_raw": gap_result["raw_penalty"],
        "gap_penalty_cap": gap_result["max_penalty"],
        "gap_penalty_details": gap_result["details"],
        "history_bonus": 0,
        "score": total,
        "recommendation_excluded": recommendation_excluded,
        "recommendation_exclusion": recommendation_exclusion,
        "recommended": eligible and not recommendation_excluded and semantic_complete and total >= minimum,
        "semantic_status": "complete" if semantic_complete else "missing",
        "score_components": {
            "role": role_score,
            "lexical_skills": round(lexical_skill_score, 2),
            "semantic_skill_evidence": semantic_skill,
            "skills": round(skill_score, 2),
            "keywords": round(keyword_score, 2),
            "location": location_score,
            "responsibilities": responsibilities,
            "domain": domain,
            "experience": experience,
            "gap_penalty": -gap_penalty,
        },
        "weighted_score_components": weighted_score_components,
        "scoring_weights": weights,
        "match_details": {
            "roles": role_matches,
            "skills": skill_matches,
            "keywords": keyword_matches,
        },
        "matched_skills": skill_matches["exact"] + skill_matches["synonyms"],
        "matched_keywords": keyword_matches["exact"] + keyword_matches["synonyms"],
        "semantic_analysis": assessment if semantic_complete else None,
        "discovery_signals": discovery_signals(job, history),
        "preference_evidence": preference_evidence,
        "large_company_evidence": large_company_evidence,
        "history_evidence": [],
        "scoring_note": "最终总分 = 加权基础分 + 关联岗位加权 + 大厂／意向公司加权 - 个人资料与岗位要求缺口扣分。基础分七项按 Profile scoring_weights 分配且合计 100；rule_score、semantic_score 和 score_components 保留原始诊断值，weighted_score_components 是实际计分值。缺口按明确资格冲突 8、核心能力／职责 4、一般缺口 1、待确认条件 2 分级，默认总扣分封顶 20；可在 Profile gap_scoring 调整。偏好池不改变搜索范围，公司或 HR 聊天历史不直接加分。",
        "reasons": reasons,
        "already_collected": job.get("collected") is True,
        "already_applied": job.get("applied"),
    }


def score_jobs(workspace: Path, input_path: Path | None, output_path: Path | None) -> dict[str, Any]:
    root = data_root(workspace)
    profile = load_json(root / "profile.json")
    history = load_json(root / "chat-history.json", [])
    assessments = load_json(root / "semantic-analysis.json", {})
    if not isinstance(assessments, dict):
        raise ValueError("语义评估文件必须是以 job_id 为键的 JSON 对象")
    source = input_path.expanduser().resolve() if input_path else root / "jobs.json"
    jobs = load_json(source)
    if not isinstance(jobs, list):
        raise ValueError("岗位文件必须是 JSON 数组")
    # 周清理只退出“当前推荐池”。已清理旧岗必须被通道再次真实发现后才能恢复，
    # 否则每日对 jobs.json 全量评分会把旧推荐全部写回。
    from weekly_recommendation_cleanup import filter_previously_cleared, load_cleanup_state

    jobs, cleared_suppressed = filter_previously_cleared(jobs, load_cleanup_state(workspace))
    scored = [score_job(job, profile, history, assessments.get(str(job.get("job_id") or ""))) for job in jobs]
    scored.sort(key=lambda item: (item["eligible"], item["score"]), reverse=True)
    target = output_path.expanduser().resolve() if output_path else root / "recommendations.json"
    save_json(target, scored)
    # 推荐档案只追加／更新，不用本轮快照覆盖旧岗位；每个真实通道独立保存分数。
    from recommendation_archive import sync_recommendations

    observed_channels: list[str] = []
    for item in scored:
        for channel in item.get("channels") or [item.get("channel") or "pc_web"]:
            if channel in ("pc_web", "mobile_app") and channel not in observed_channels:
                observed_channels.append(channel)
    archive_results = []
    for channel in observed_channels or ["pc_web"]:
        channel_items = [
            item for item in scored
            if channel in (item.get("channels") or [item.get("channel") or "pc_web"])
        ]
        archive_results.append(sync_recommendations(workspace, channel, channel_items, target))
    return {
        "ok": True,
        "input": str(source),
        "output": str(target),
        "count": len(scored),
        "recommendedCount": sum(1 for item in scored if item["recommended"]),
        "semanticCompleteCount": sum(1 for item in scored if item["semantic_status"] == "complete"),
        "clearedSuppressedCount": len(cleared_suppressed),
        "clearedSuppressedJobIds": cleared_suppressed,
        "archive": archive_results,
        "recommendations": scored,
    }


def build_shortlist(
    jobs: list[dict[str, Any]],
    profile: dict[str, Any],
    history: list[dict[str, Any]],
    per_query: int = 1,
    limit: int = 24,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """列表初筛只按经验年限调整，不因标题中的资深／专家等字样扣分。"""
    merged: dict[str, dict[str, Any]] = {}
    query_order: list[str] = []
    for raw in jobs:
        job_id = str(raw.get("job_id") or "").strip()
        if not job_id:
            continue
        job = merged.setdefault(job_id, {**raw, "queries": []})
        queries = raw.get("queries") or [raw.get("query") or raw.get("source") or "未标记来源"]
        for query in queries:
            label = str(query)
            if label not in job["queries"]:
                job["queries"].append(label)
            if label not in query_order:
                query_order.append(label)
        for field in ("hr_name", "salary", "experience", "education", "location", "description", "url"):
            if not job.get(field) and raw.get(field):
                job[field] = raw[field]

    for job in merged.values():
        preliminary = score_job(job, profile, history, None)
        job["preliminary_score"] = preliminary["score"]
        job["preliminary_components"] = preliminary["score_components"]
        experience = str(job.get("experience") or "")
        title = str(job.get("title") or "")
        penalty = 0
        if "10年以上" in experience:
            penalty += 12
        elif "5-10年" in experience:
            penalty += 8
        elif "3-5年" in experience:
            penalty += 3
        entry_boost = 0
        if "在校/应届" in experience or "校招" in title or "应届" in title:
            entry_boost += 4
        if "实习" in title:
            entry_boost += 3
        if "助理" in title or "培训生" in title or "管培生" in title:
            entry_boost += 2
        if "经验不限" in experience:
            entry_boost += 1
        job["shortlist_priority"] = preliminary["score"] - penalty + entry_boost
        job["shortlist_experience_penalty"] = penalty
        job["shortlist_entry_boost"] = entry_boost
        job["shortlist_company_exclusions"] = contains_any(
            str(job.get("company") or ""), profile.get("excluded_companies", [])
        )
        job["shortlist_exclusion_reasons"] = []
        if any(word in title for word in ("销售", "店员", "店长", "带看", "教师", "老师", "讲师", "客服", "主播")):
            job["shortlist_exclusion_reasons"].append("命中明显偏题标题")
        if job["shortlist_company_exclusions"]:
            job["shortlist_exclusion_reasons"].append(
                "命中排除公司：" + "、".join(job["shortlist_company_exclusions"])
            )
        job["shortlist_excluded"] = bool(job["shortlist_exclusion_reasons"])

    selected: dict[str, dict[str, Any]] = {}
    for query in query_order:
        candidates = [
            job for job in merged.values()
            if query in job["queries"] and not job["shortlist_excluded"]
        ]
        candidates.sort(key=lambda job: (-job["shortlist_priority"], job["job_id"]))
        for job in candidates[:max(0, per_query)]:
            selected[job["job_id"]] = job
    remaining = sorted(
        (job for job in merged.values() if not job["shortlist_excluded"]),
        key=lambda job: (-job["shortlist_priority"], job["job_id"]),
    )
    for job in remaining:
        if len(selected) >= max(0, limit):
            break
        selected[job["job_id"]] = job
    listings = sorted(merged.values(), key=lambda job: (-job["shortlist_priority"], job["job_id"]))
    shortlist = sorted(selected.values(), key=lambda job: (-job["shortlist_priority"], job["job_id"]))
    return listings, shortlist


def shortlist_jobs(workspace: Path, input_path: Path | None, output_path: Path | None) -> dict[str, Any]:
    root = data_root(workspace)
    profile = load_json(root / "profile.json")
    history = load_json(root / "chat-history.json", [])
    config = profile.get("candidate_discovery", {})
    source = input_path.expanduser().resolve() if input_path else root / "jobs.json"
    jobs = load_json(source)
    if not isinstance(jobs, list):
        raise ValueError("初筛输入必须是 JSON 数组")
    per_query = int(config.get("shortlist_per_query", 1))
    limit = int(config.get("detail_limit", 24))
    listings, shortlist = build_shortlist(jobs, profile, history, per_query, limit)
    target = output_path.expanduser().resolve() if output_path else root / "shortlist-result.json"
    result = {
        "ok": True,
        "input": str(source),
        "output": str(target),
        "uniqueJobCount": len(listings),
        "shortlistCount": len(shortlist),
        "titleSeniorityPenaltyRemoved": True,
        "listings": listings,
        "shortlist": shortlist,
    }
    save_json(target, result)
    return result


def safe_output_component(value: Any) -> str:
    label = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "-", str(value or "未命名岗位")).strip(" .")
    return re.sub(r"\s+", " ", label)[:120] or "未命名岗位"


def flatten_job_records(value: Any) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            records.extend(flatten_job_records(item))
    elif isinstance(value, dict):
        if value.get("title") and (value.get("job_id") or value.get("url")):
            records.append(value)
        for item in value.values():
            if isinstance(item, (list, dict)):
                records.extend(flatten_job_records(item))
    return records


def preferred_resume_queue(workspace: Path) -> dict[str, Any]:
    """列出偏好池中尚未生成定制简历的岗位，缺完整 JD 时只排队不编造。"""
    root = data_root(workspace)
    profile = load_json(root / "profile.json")
    jobs = flatten_job_records(load_json(root / "jobs.json", []))
    jobs.extend(flatten_job_records(load_json(root / "account-jobs.json", [])))
    master = root / "resume-library" / "master.md"
    projects = root / "resume-library" / "projects.md"
    resume_library_ready = all(path.exists() and path.read_text(encoding="utf-8-sig").strip() for path in (master, projects))
    queue: list[dict[str, Any]] = []
    for item in profile.get("preferred_job_pool", []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("job_title") or "").strip()
        company = str(item.get("company") or "").strip()
        if not title:
            continue
        matched_job = next((
            job for job in jobs
            if (item.get("job_id") and str(job.get("job_id")) == str(item.get("job_id")))
            or (
                normalized(job.get("title")) == normalized(title)
                and company_name_matches(str(job.get("company") or company), company)
            )
        ), None)
        channel = str((matched_job or item).get("channel") or "pc_web")
        if channel not in ("pc_web", "mobile_app"):
            channel = "pc_web"
        output_dir = root / "outputs" / channel / f"{safe_output_component(company)}-{safe_output_component(title)}"
        docx_files = sorted(output_dir.glob("*.docx")) if output_dir.exists() else []
        job_id = (matched_job or item).get("job_id")
        if RECOMMENDATION_EXCLUSIONS.is_excluded(profile, job_id):
            status_value = RECOMMENDATION_EXCLUSIONS.EXCLUDED_STATUS
        elif docx_files:
            status_value = "already_generated"
        elif not resume_library_ready:
            status_value = "needs_resume_library"
        elif not matched_job or not str(matched_job.get("description") or "").strip():
            status_value = "needs_job_detail"
        else:
            status_value = "ready"
        routing_job = dict(matched_job or item)
        routing_job.update({"title": title, "company": company})
        portfolio_link = RESUME_ROUTING.choose_portfolio(routing_job, profile)
        queue.append({
            "job_id": job_id,
            "title": title,
            "company": company,
            "interaction_type": item.get("interaction_type"),
            "priority": item.get("priority", "normal"),
            "status": status_value,
            "recommendation_excluded": status_value == RECOMMENDATION_EXCLUSIONS.EXCLUDED_STATUS,
            "url": (matched_job or item).get("url"),
            "job_detail_ready": bool(matched_job and str(matched_job.get("description") or "").strip()),
            "output_dir": str(output_dir),
            "existing_docx": [str(path) for path in docx_files],
            "portfolio_link": portfolio_link,
            "resume_sources": ["master.md", "projects.md", "profile.json"],
            "next_action": {
                RECOMMENDATION_EXCLUSIONS.EXCLUDED_STATUS: RECOMMENDATION_EXCLUSIONS.EXCLUDED_REASON,
                "already_generated": "保留现有简历，不重复生成",
                "needs_resume_library": "先补充主简历和项目素材",
                "needs_job_detail": "先从 BOSS 岗位详情或用户资料补齐完整 JD，再生成简历",
                "ready": "读取完整 JD 与真实简历，完成语义评估后生成 DOCX 和匹配摘要",
            }[status_value],
        })
    result = {
        "ok": True,
        "queue": queue,
        "count": len(queue),
        "alreadyGeneratedCount": sum(item["status"] == "already_generated" for item in queue),
        "readyCount": sum(item["status"] == "ready" for item in queue),
        "excludedRecommendationCount": sum(item["status"] == RECOMMENDATION_EXCLUSIONS.EXCLUDED_STATUS for item in queue),
        "needsJobDetailCount": sum(item["status"] == "needs_job_detail" for item in queue),
        "needsResumeLibraryCount": sum(item["status"] == "needs_resume_library" for item in queue),
    }
    save_json(root / "preferred-resume-queue.json", result)
    return result


def discovery_plan(workspace: Path) -> dict[str, Any]:
    """目标岗位全国搜索＋账号期望岗位纯推荐；偏好池只参与审核加权。"""
    root = data_root(workspace)
    profile = load_json(root / "profile.json")
    config = profile.get("candidate_discovery", {})
    pool = profile.get("preferred_job_pool", [])
    directions: list[dict[str, Any]] = []
    roles: list[dict[str, str]] = []
    seen_directions: set[tuple[str, str]] = set()
    seen_roles: set[str] = set()

    def add_role(role: Any, source: str, priority: str) -> None:
        label = str(role or "").strip()
        key = normalized(label)
        if not label or key in seen_roles:
            return
        seen_roles.add(key)
        roles.append({"query": label, "source": source, "priority": priority})

    for role in profile.get("target_roles", []):
        add_role(role, "target_roles", "high")
    for item in pool:
        if not isinstance(item, dict):
            continue
        source_title = str(item.get("job_title") or "").strip()
        priority = str(item.get("priority", "normal"))
        for role in item.get("related_roles", []):
            key = (str(role), source_title)
            if key in seen_directions:
                continue
            seen_directions.add(key)
            directions.append({
                "role": str(role),
                "source_job": source_title,
                "interaction_type": item.get("interaction_type"),
                "priority": priority,
                "used_for": "仅用于岗位审核阶段的标题关联加权，不生成搜索方向",
            })

    preferred_cities = {
        normalized(city)
        for key in ("preferred_locations", "acceptable_locations")
        for city in profile.get(key, [])
        if normalized(city)
    }
    search_queue: list[dict[str, Any]] = []
    for role in roles:
        search_queue.append({
            "query": role["query"],
            "city": None,
            "locationScope": "nationwide",
            "roleSource": role["source"],
            "priority": role["priority"],
            "keywordless": False,
            "used_for": "在 BOSS 全国范围按岗位方向搜索；进入具体岗位页读取真实城市，再按 Profile 加权",
        })
    recommendation_config = config.get("expected_job_recommendations", {})
    expected_enabled = recommendation_config.get("enabled", True) is not False
    if expected_enabled:
        search_queue.append({
            "query": None,
            "city": None,
            "locationScope": "boss_expected_job",
            "roleSource": "boss_expected_job_recommendations",
            "priority": "high",
            "keywordless": True,
            "expectedJobs": "read_all_from_account",
            "used_for": "逐个读取 BOSS 账号中期望岗位的纯推荐列表，不填写关键词，也不额外设置城市过滤",
        })
    try:
        offset = max(0, int(config.get("search_offset", 0)))
        limit = max(1, int(config.get("max_searches_per_run", 32)))
    except (TypeError, ValueError) as exc:
        raise ValueError("candidate_discovery 的 search_offset 和 max_searches_per_run 必须是整数") from exc
    searches = search_queue[offset:offset + limit]
    next_offset = offset + len(searches)
    result = {
        "ok": True,
        "note": "候选范围由 Profile 目标岗位全国搜索和 BOSS 期望岗位纯推荐共同构成；偏好池只在审核评估阶段加权，不生成搜索方向。城市在详情页读取后加权。",
        "candidateSource": "profile_roles_and_boss_expected_recommendations" if expected_enabled else "profile_driven_boss_search",
        "preferredPoolInfluencesDiscovery": False,
        "expectedJobRecommendationEnabled": expected_enabled,
        "expectedJobRecommendationMode": "all_account_expected_jobs_keywordless" if expected_enabled else None,
        "locationScope": "nationwide_keyword_search_plus_account_recommendations",
        "cityFilterAtSearch": False,
        "cityScoringAfterJobDetail": True,
        "preferredJobPoolCount": len(pool),
        "roleCount": len(roles),
        "cityCount": len(preferred_cities),
        "totalSearches": len(search_queue),
        "searchOffset": offset,
        "nextSearchOffset": next_offset if next_offset < len(search_queue) else 0,
        "hasMore": next_offset < len(search_queue),
        "searches": searches,
        "searchQueue": search_queue,
        "associationDirections": directions,
        "standardWorkflow": [
            "读取并校验 Profile、主简历和项目素材",
            "按 target_roles 生成全国关键词搜索，并读取账号全部期望岗位的无关键词纯推荐列表",
            "合并去重后执行列表初筛；只按经验年限调整，不因标题中的资深／专家等字样扣分",
            "进入具体岗位页读取完整 JD、真实城市与状态，完成真实简历语义评估",
            "叠加偏好池关联岗位加权和大厂／意向公司偏好加权，按 minimum_score 推荐",
            "仅在获得当次或持久授权后收藏，逐条核验并记录结果",
        ],
    }
    save_json(root / "discovery-plan.json", result)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "status", "score", "discovery", "shortlist", "resume-queue"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "init":
            result = init_data(args.workspace)
        elif args.command == "status":
            result = status(args.workspace)
        elif args.command == "discovery":
            result = discovery_plan(args.workspace)
        elif args.command == "shortlist":
            result = shortlist_jobs(args.workspace, args.input, args.output)
        elif args.command == "resume-queue":
            result = preferred_resume_queue(args.workspace)
        else:
            result = score_jobs(args.workspace, args.input, args.output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
