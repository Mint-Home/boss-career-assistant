#!/usr/bin/env python3
"""Validate JD-specific resume content plans without storing private resume facts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable

PLAN_VERSION = 1
ALLOWED_TAGS = {"<b>", "</b>"}
FIXED_SECTION_TITLES = ("教育背景", "项目开发经历", "实习 × 活动经历", "技能栈")


def plan_key(channel: str, job_id: str) -> str:
    if channel not in {"pc_web", "mobile_app"}:
        raise ValueError(f"未知简历通道：{channel}")
    if not str(job_id or "").strip():
        raise ValueError("定向内容方案必须绑定真实 job_id")
    return f"{channel}:{job_id}"


def jd_fingerprint(job: dict[str, Any]) -> str:
    source = "\n".join(str(job.get(field) or "").strip() for field in ("title", "company", "description"))
    if not str(job.get("description") or "").strip():
        raise ValueError("生成 JD 指纹前必须提供完整 JD")
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def plain_text(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).strip()


def validate_rich_text(value: Any, label: str, minimum: int = 12) -> str:
    text = str(value or "").strip()
    tags = re.findall(r"</?[^>]+>", text)
    if any(tag not in ALLOWED_TAGS for tag in tags):
        raise ValueError(f"{label} 只允许使用 <b> 加粗标签")
    if text.count("<b>") != text.count("</b>"):
        raise ValueError(f"{label} 的加粗标签未闭合")
    cleaned = plain_text(text)
    if len(cleaned) < minimum:
        raise ValueError(f"{label} 内容过短，必须写明真实动作、方法或交付")
    if re.search(r"TODO|待填写|待补充|placeholder|\{\{|\}\}", cleaned, re.I):
        raise ValueError(f"{label} 含未解决占位文本")
    return text


def comparable_bullet(value: Any) -> str:
    """去掉排版标签和条目前缀，识别换标签后仍然复制的项目 bullet。"""
    text = plain_text(value)
    text = re.sub(r"^[^：:]{1,24}[：:]", "", text)
    return re.sub(r"[\s，。；、,.;：:|/／（）()\-—_]+", "", text).casefold()


def validate_section4_strategy(
    plan: dict[str, Any],
    section4: dict[str, Any],
    strategy: dict[str, Any] | None,
    expected_key: str,
) -> None:
    """plan_version=2 启用新策略；旧方案保持可读，但不会被标记为已符合新策略。"""
    try:
        version = int(plan.get("plan_version", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{expected_key}：plan_version 必须是整数") from exc
    if version < 2:
        return
    if not strategy or not strategy.get("mode"):
        raise ValueError(f"{expected_key}：新版方案必须提供第四板块策略判定")
    expected_mode = str(strategy["mode"])
    mode = str(section4.get("mode") or "")
    allowed_modes = {expected_mode}
    if expected_mode == "advantages":
        allowed_modes.add("bonus")
    if mode not in allowed_modes:
        raise ValueError(f"{expected_key}：第四板块应采用 {expected_mode} 策略，当前为 {mode}")
    differentiation = str(section4.get("differentiation") or "").strip()
    if len(differentiation) < 8:
        raise ValueError(f"{expected_key}：第四板块必须说明与项目开发经历的差异化")
    evidence = str(section4.get("evidence") or "")
    if strategy.get("gameCompany") and "gaming-experience.md" not in evidence:
        raise ValueError(f"{expected_key}：游戏公司第四板块必须引用真实游玩经历 gaming-experience.md")
    if strategy.get("aiSkillRequired"):
        ai_text = " ".join(plain_text(item) for item in section4.get("items") or [])
        if not re.search(r"AI|AIGC|大模型|LLM|Agent|Cursor|Claude|ComfyUI|Midjourney|Stable Diffusion|Unity MCP", ai_text, re.I):
            raise ValueError(f"{expected_key}：AI 技能岗位第四板块必须写明真实 AI 工作流证据")


def validate_plan(
    plan: dict[str, Any],
    job: dict[str, Any],
    known_projects: Iterable[str],
    strategy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise ValueError("定向内容方案必须是对象")
    channel = str(plan.get("channel") or job.get("channel") or "")
    job_id = str(plan.get("job_id") or job.get("job_id") or "")
    expected_key = plan_key(channel, job_id)
    if str(job.get("job_id") or "") != job_id:
        raise ValueError(f"{expected_key}：方案与岗位 job_id 不一致")
    if plan.get("jd_fingerprint") != jd_fingerprint(job):
        raise ValueError(f"{expected_key}：JD 已变化或方案指纹缺失，必须重新定向")
    if not str(plan.get("focus") or "").strip():
        raise ValueError(f"{expected_key}：缺少岗位定向重点")

    section4 = plan.get("section4")
    if not isinstance(section4, dict):
        raise ValueError(f"{expected_key}：缺少动态第四分区")
    title = str(section4.get("title") or "").strip()
    if not 2 <= len(title) <= 24:
        raise ValueError(f"{expected_key}：第四分区标题长度须为 2–24 字")
    if title in FIXED_SECTION_TITLES:
        raise ValueError(f"{expected_key}：第四分区标题与其他固定分区重复")
    mode = str(section4.get("mode") or "").strip()
    if mode not in {"ai", "games", "bonus", "combined", "advantages"}:
        raise ValueError(f"{expected_key}：第四分区 mode 无效")
    items = section4.get("items")
    if not isinstance(items, list) or len(items) != 3:
        raise ValueError(f"{expected_key}：第四分区必须正好 3 条真实内容")
    section4["items"] = [validate_rich_text(item, f"{expected_key} 第四分区第 {i} 条") for i, item in enumerate(items, 1)]
    if not section4.get("evidence"):
        raise ValueError(f"{expected_key}：第四分区必须记录真实证据来源")
    validate_section4_strategy(plan, section4, strategy, expected_key)

    try:
        plan_version = int(plan.get("plan_version", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{expected_key}：plan_version 必须是整数") from exc
    expanded_projects = plan_version >= 3
    projects = plan.get("projects")
    expected_project_count = 5 if expanded_projects else 4
    if not isinstance(projects, list) or len(projects) != expected_project_count:
        raise ValueError(f"{expected_key}：必须选择正好 {expected_project_count} 个真实主项目")
    project_strategy = (strategy or {}).get("projectSelection") or {}
    film_related = bool(project_strategy.get("filmRelated"))
    film_project_count = 0
    known = set(known_projects)
    seen = set()
    total_bullets = 0
    for index, project in enumerate(projects, 1):
        if not isinstance(project, dict):
            raise ValueError(f"{expected_key}：项目 {index} 必须是对象")
        name = str(project.get("name") or "").strip()
        if name not in known:
            raise ValueError(f"{expected_key}：项目 {name!r} 不在真实项目库中")
        if name in seen:
            raise ValueError(f"{expected_key}：项目 {name!r} 重复")
        seen.add(name)
        project_kind = str(project.get("project_kind") or "").strip()
        if project_kind not in {"", "film", "development"}:
            raise ValueError(f"{expected_key}／{name}：project_kind 仅允许 film 或 development")
        if project_kind == "film":
            film_project_count += 1
            if not film_related:
                raise ValueError(f"{expected_key}／{name}：非影视方向岗位不得使用影视定向项目标记")
        bullets = project.get("items")
        if not isinstance(bullets, list) or not bullets:
            raise ValueError(f"{expected_key}／{name}：必须提供定制要点")
        if expanded_projects:
            maximum = 3 if index <= 2 else 2
            if len(bullets) > maximum:
                raise ValueError(f"{expected_key}／{name}：第 {index} 个主项目最多 {maximum} 条要点，须按相关性控制详略")
        elif len(bullets) != 3:
            raise ValueError(f"{expected_key}／{name}：旧版四项目方案必须正好 3 条定制要点")
        total_bullets += len(bullets)
        project["items"] = [
            validate_rich_text(item, f"{expected_key}／{name} 第 {bullet_index} 条")
            for bullet_index, item in enumerate(bullets, 1)
        ]
        tags = project.get("tags") or []
        if not isinstance(tags, list) or len(tags) > 4 or any(not str(tag).strip() for tag in tags):
            raise ValueError(f"{expected_key}／{name}：标签必须是非空文本且最多 4 个")
        if not project.get("evidence"):
            raise ValueError(f"{expected_key}／{name}：必须记录真实证据来源")
    if expanded_projects and total_bullets > 10:
        raise ValueError(f"{expected_key}：五个主项目合计最多 10 条要点，当前为 {total_bullets} 条")
    other_projects = plan.get("other_projects") or []
    if expanded_projects and (not isinstance(other_projects, list) or len(other_projects) != 2):
        raise ValueError(f"{expected_key}：新版方案必须补充正好 2 个其他项目")
    if not expanded_projects and other_projects:
        raise ValueError(f"{expected_key}：其他项目需要 plan_version=3 的五主项目方案")
    for index, project in enumerate(other_projects, 1):
        if not isinstance(project, dict):
            raise ValueError(f"{expected_key}：其他项目 {index} 必须是对象")
        name = str(project.get("name") or "").strip()
        if name not in known:
            raise ValueError(f"{expected_key}：其他项目 {name!r} 不在真实项目库中")
        if name in seen:
            raise ValueError(f"{expected_key}：项目 {name!r} 在主项目或其他项目中重复")
        seen.add(name)
        project_kind = str(project.get("project_kind") or "").strip()
        if project_kind not in {"", "film", "development"}:
            raise ValueError(f"{expected_key}／{name}：project_kind 仅允许 film 或 development")
        if project_kind == "film":
            film_project_count += 1
            if not film_related:
                raise ValueError(f"{expected_key}／{name}：非影视方向岗位不得使用影视定向项目标记")
        meta = str(project.get("meta") or "").strip()
        if not 2 <= len(plain_text(meta)) <= 80 or meta != plain_text(meta):
            raise ValueError(f"{expected_key}／{name}：其他项目 meta 须为 2–80 字纯文本类型／时间信息")
        description = validate_rich_text(project.get("description"), f"{expected_key}／{name} 其他项目简述", minimum=8)
        if len(plain_text(description)) > 100:
            raise ValueError(f"{expected_key}／{name}：其他项目简述最多 100 字")
        project["description"] = description
        if not project.get("evidence"):
            raise ValueError(f"{expected_key}／{name}：其他项目必须记录真实证据来源")
    if film_project_count > int(project_strategy.get("maxFilmProjects") or 0):
        raise ValueError(f"{expected_key}：影视方向岗位第二板块最多选配 2 个影视项目，当前为 {film_project_count} 个")
    project_bullets = {
        comparable_bullet(item)
        for project in projects
        for item in project.get("items") or []
    }
    project_bullets.update(comparable_bullet(project.get("description")) for project in other_projects)
    for index, item in enumerate(section4["items"], 1):
        if comparable_bullet(item) in project_bullets:
            raise ValueError(f"{expected_key}：第四分区第 {index} 条与项目开发经历重复，请改为补充证据")
    return plan


def load_plans(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict) or not isinstance(payload.get("plans"), dict):
        raise ValueError("resume-content-plans.json 必须包含 plans 对象")
    return payload["plans"]


def save_plans(path: Path, plans: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "version": PLAN_VERSION,
        "plans": plans,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
