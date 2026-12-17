#!/usr/bin/env python3
"""Build a concise, JD-aware BOSS greeting from the local candidate profile."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

FILM_DIRECTION_PATTERN = re.compile(
    r"(?:影视|电影|编导|编剧|导演|摄影|摄像|动画|视听|分镜|后期|制片|纪录片|caption|tvc|短剧)",
    re.I,
)
VR_DEVICE_PATTERN = re.compile(
    r"(?:虚拟现实|增强现实|混合现实|quest|pico|头显|(?:^|[^a-z])(?:vr|ar|xr)(?:$|[^a-z]))",
    re.I,
)
UNITY_PATTERN = re.compile(r"unity", re.I)
UNREAL_PATTERN = re.compile(r"(?:unreal|虚幻|ue\s*[45]|ue\s*(?:引擎|开发|蓝图)|(?:^|[^a-z])ue(?:$|[^a-z]))", re.I)
COLLABORATION_PATTERN = re.compile(
    r"(?:团队协作|团队合作|项目管理|跨部门|跨团队|沟通协作|协调能力|合作能力|执行力|game\s*jam)",
    re.I,
)
AI_PATTERN = re.compile(
    r"(?:人工智能|大模型|生成式|aigc|llm|agent|comfyui|stable diffusion|midjourney|"
    r"claude(?:\s*code)?|cursor|kimi|ai\s*(?:能力|工具|工作流|coding|编程|生成|创作|产品|评测|数据|模型)|"
    r"(?:^|[^a-z])ai(?:$|[^a-z]))",
    re.I,
)


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _job_text(job: dict[str, Any]) -> str:
    return _clean(" ".join(str(job.get(key) or "") for key in ("title", "description")))


def _greeting_profile(profile: dict[str, Any] | None) -> dict[str, Any]:
    current = profile or {}
    candidate = current.get("candidate", {})
    return candidate.get("greeting", {}) if isinstance(candidate, dict) else {}


def _matching_strengths(job: dict[str, Any], config: dict[str, Any]) -> list[str]:
    """Select only configured, JD-relevant strengths; never invent candidate facts."""
    text = _job_text(job)
    configured = config.get("strengths", {})
    strengths: list[str] = []

    def add(key: str) -> None:
        value = _clean(configured.get(key))
        if value:
            strengths.append(value.rstrip("。；"))

    if FILM_DIRECTION_PATTERN.search(text):
        add("film")

    engines: list[str] = []
    if UNITY_PATTERN.search(text):
        engines.append("Unity")
    if UNREAL_PATTERN.search(text):
        engines.append("Unreal／UE")
    engine_template = _clean(configured.get("engine_template"))
    if engines and engine_template:
        strengths.append(engine_template.format(engines="、".join(engines)).rstrip("。；"))

    if VR_DEVICE_PATTERN.search(text):
        add("vr")
    if COLLABORATION_PATTERN.search(text):
        add("collaboration")
    if AI_PATTERN.search(text):
        add("ai")
    return strengths[:3]


def compose_greeting(
    job: dict[str, Any],
    recommendation: dict[str, Any],
    portfolio: str,
    projects: list[dict[str, Any]],
    profile: dict[str, Any] | None = None,
) -> str:
    """Compose from the real JD and local profile; legacy evidence arguments remain compatible."""
    del recommendation, projects
    title = _clean(job.get("title"))
    company = _clean(job.get("company"))
    if not title or not company:
        raise ValueError("打招呼语缺少真实公司或岗位名称")
    parsed = urlparse(portfolio)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("打招呼语作品入口必须是有效的 HTTP(S) 地址")

    config = _greeting_profile(profile)
    background = _clean(config.get("background")).rstrip("。")
    if not background:
        raise ValueError("本地 profile.json 缺少 candidate.greeting.background；不得使用他人背景生成打招呼语")
    if FILM_DIRECTION_PATTERN.search(_job_text(job)):
        film_background = _clean(config.get("film_background")).rstrip("。")
        if film_background:
            background += f"，{film_background}"
    strengths = _matching_strengths(job, config)
    evidence = f"{'；'.join(strengths)}。" if strengths else ""
    greeting = f"您好，{background}。{evidence}具体作品可见：{portfolio}，期待进一步沟通。"
    if len(greeting) > 320:
        raise ValueError("打招呼语超过 320 字，需精简证据")
    return greeting
