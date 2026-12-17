#!/usr/bin/env python3
"""Choose portfolio and project strategies from the job and local profile."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

TECHNICAL_PORTFOLIO_CATEGORY = "技术类岗位（含游戏公司）"
GAME_PORTFOLIO_CATEGORY = "游戏公司非技术岗位"
DESIGN_PORTFOLIO_CATEGORY = "非游戏公司设计类岗位"

TECHNICAL_TITLE_KEYWORDS = (
    "技术美术", "技术策划", "技术开发", "开发工程师", "工程师", "程序", "软件开发",
    "客户端", "服务端", "引擎", "渲染", "pcg", "houdini", "unity", "unreal",
    "ue开发", "ue 开发", "动捕工具", "数据工程", "dataset engineer", "mlops",
    "technical artist", "technical designer", "developer", "programmer",
)
GAME_COMPANY_ALIASES = (
    "游戏", "互动娱乐", "互娱", "手游", "网游", "电竞",
    "米哈游", "莉莉丝", "库洛", "funplus", "趣加", "途游", "凉屋", "深蓝互动", "诸葛瓜",
    "不鸣科技", "booming tech", "红海科技", "红海无限", "沐瞳", "moonton", "garena",
    "loopit", "沉浸机遇", "乐元素", "吉比特", "易玩（上海）",
    "原力数字科技", "上海敬游", "破壳创智", "taptap", "心动", "网易游戏", "腾讯游戏",
    "绿洲工作室", "叠纸", "鹰角", "育碧", "游族", "巨人网络", "完美世界", "西山居", "淘米",
)
# 综合集团的名称本身不能证明当前岗位属于游戏业务，须由岗位标题补充证据。
GAME_BUSINESS_TITLE_CLUES = ("游戏", "绿洲工作室")
BROAD_GAME_GROUPS = ("腾讯", "字节跳动")


def normalized(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def is_technical_role(job: dict[str, Any], profile: dict[str, Any] | None = None) -> bool:
    """Classify by the job title, not by technical words scattered through the JD."""
    title = normalized(job.get("title"))
    configured = (profile or {}).get("portfolio_routing", {}).get("technical_title_keywords", [])
    keywords = tuple(configured) + TECHNICAL_TITLE_KEYWORDS
    if any(normalized(keyword) and normalized(keyword) in title for keyword in keywords):
        return True
    return bool(re.search(r"(?:^|[^a-z])ta(?:$|[^a-z])", title))


def is_game_company(job: dict[str, Any], profile: dict[str, Any] | None = None) -> bool:
    """Use company identity/industry evidence; never infer it from a game-flavoured JD alone."""
    company = normalized(job.get("company"))
    industry = normalized(" ".join(str(job.get(key) or "") for key in ("company_industry", "company_type", "industry", "company_tags")))
    configured = (profile or {}).get("portfolio_routing", {}).get("game_company_aliases", [])
    aliases = tuple(configured) + GAME_COMPANY_ALIASES
    if any(normalized(alias) and normalized(alias) in f"{company} {industry}" for alias in aliases):
        return True
    title = normalized(job.get("title"))
    return any(group in company for group in BROAD_GAME_GROUPS) and any(clue in title for clue in GAME_BUSINESS_TITLE_CLUES)


AI_TITLE_PATTERN = re.compile(
    r"(?:人工智能|大模型|生成式|aigc|llm|agent|(?:^|[^a-z])ai(?:$|[^a-z]))",
    re.I,
)
AI_WORKFLOW_PATTERN = re.compile(
    r"(?:人工智能|大模型|生成式|aigc|llm|comfyui|stable diffusion|midjourney|"
    r"cursor|claude|unity mcp|ai\s*(?:工具|工作流|coding|编程|生成|创作|产品|评测|数据|模型)|agent)",
    re.I,
)


def has_ai_skill_requirement(job: dict[str, Any]) -> bool:
    """识别标题或 JD 中真实的 AI 技能／工作流要求，不把普通“AI 对手”当作要求。"""
    title = normalized(job.get("title"))
    description = normalized(job.get("description"))
    return bool(AI_TITLE_PATTERN.search(title) or AI_WORKFLOW_PATTERN.search(description))


FILM_DIRECTION_PATTERN = re.compile(
    r"(?:影视|电影|编剧|导演|摄影|摄像|动画|视听|分镜|后期|制片|纪录片|caption|tvc|短剧)",
    re.I,
)


def project_selection_strategy(job: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """识别影视相关岗位，并从本地 Profile 读取用户自己的优先项目。"""
    title = normalized(job.get("title"))
    description = normalized(job.get("description"))
    matches = list(dict.fromkeys(match.group(0) for match in FILM_DIRECTION_PATTERN.finditer(f"{title} {description}")))
    film_related = bool(matches)
    configured = (profile or {}).get("project_preferences", {}).get("film_projects", [])
    preferred = [str(value).strip() for value in configured if str(value).strip()] if isinstance(configured, list) else []
    return {
        "mode": "film_crossmedia" if film_related else "role_relevant",
        "filmRelated": film_related,
        "maxFilmProjects": 2 if film_related else 0,
        "preferredFilmProjects": preferred if film_related else [],
        "label": (
            "影视方向岗位：第二板块可选配 1–2 个真实影视项目；优先顺序来自本地 project_preferences.film_projects，其余位置保留与 JD 相关的证据"
            if film_related else
            "非影视方向岗位：第二板块按 JD 选择相关项目，不使用 project_kind=film 的影视定向标记"
        ),
        "evidence": matches[:8],
    }


def section4_strategy(job: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """为第四板块选择补充证据；第二板块已展开的开发过程不应在此复述。"""
    game_company = is_game_company(job, profile)
    ai_required = has_ai_skill_requirement(job)
    if game_company and ai_required:
        return {
            "mode": "combined",
            "priority": "ai_workflow_then_gameplay",
            "label": "AI 工作流优先，并补充与岗位相关的真实游玩经历",
            "gameCompany": True,
            "aiSkillRequired": True,
        }
    if game_company:
        return {
            "mode": "games",
            "priority": "gameplay_first",
            "label": "优先使用 gaming-experience.md 中与岗位类型相关的真实游玩经历及平台",
            "gameCompany": True,
            "aiSkillRequired": False,
        }
    if ai_required:
        return {
            "mode": "ai",
            "priority": "ai_workflow_first",
            "label": "优先写真实 AI 工具链、输入输出、人工判断与验证流程，不复述项目 bullet",
            "gameCompany": False,
            "aiSkillRequired": True,
        }
    return {
        "mode": "advantages",
        "priority": "cross_evidence_advantages",
        "label": "从 JD 与自身证据的交集中提炼差异化优势；明确加分项可使用 bonus 模式",
        "gameCompany": False,
        "aiSkillRequired": False,
    }


def _configured_portfolio(profile: dict[str, Any] | None, category: str) -> str:
    current = profile or {}
    links = current.get("portfolio_links", {})
    routing = current.get("portfolio_routing", {})
    legacy_keys = {
        TECHNICAL_PORTFOLIO_CATEGORY: "technical_roles",
        GAME_PORTFOLIO_CATEGORY: "game_company_non_technical_roles",
        DESIGN_PORTFOLIO_CATEGORY: "non_game_design_roles",
    }
    aliases = {
        DESIGN_PORTFOLIO_CATEGORY: ("非游戏交互类设计岗", "个人网页"),
    }
    candidates = [links.get(category), routing.get(legacy_keys[category])]
    candidates.extend(links.get(key) for key in aliases.get(category, ()))
    return next((str(value).strip() for value in candidates if str(value or "").strip()), "")


def _require_portfolio(profile: dict[str, Any] | None, category: str) -> str:
    url = _configured_portfolio(profile, category)
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"本地 profile.json 缺少有效的作品地址：portfolio_links.{category}")
    return url


def portfolio_decision(job: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, str]:
    """Return a portfolio category and the URL configured in the local profile."""
    technical = is_technical_role(job, profile)
    game_company = is_game_company(job, profile)
    if technical:
        category = TECHNICAL_PORTFOLIO_CATEGORY
    elif game_company:
        category = GAME_PORTFOLIO_CATEGORY
    else:
        category = DESIGN_PORTFOLIO_CATEGORY
    return {
        "url": _configured_portfolio(profile, category),
        "category": category,
        "technical": str(technical).lower(),
        "gameCompany": str(game_company).lower(),
    }


def choose_portfolio(job: dict[str, Any], profile: dict[str, Any] | None = None) -> str:
    return _require_portfolio(profile, portfolio_decision(job, profile)["category"])


def choose_greeting_portfolio(job: dict[str, Any], profile: dict[str, Any] | None = None) -> str:
    """Greetings use the game portfolio for game companies and the design portfolio otherwise."""
    category = GAME_PORTFOLIO_CATEGORY if is_game_company(job, profile) else DESIGN_PORTFOLIO_CATEGORY
    return _require_portfolio(profile, category)
