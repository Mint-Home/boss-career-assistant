#!/usr/bin/env python3
"""Evidence-bound, configurable deductions for profile-to-JD gaps."""
from __future__ import annotations

import re
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "max_penalty": 20.0,
    "severity_weights": {
        "critical": 8.0,
        "major": 4.0,
        "minor": 1.0,
        "unconfirmed": 2.0,
    },
}
SEVERITY_LABELS = {
    "critical": "明确资格冲突",
    "major": "核心能力／职责缺口",
    "minor": "一般匹配缺口",
    "unconfirmed": "待确认条件",
}
CRITICAL_MARKERS = ("不匹配", "不符合", "明确限定", "硬性要求", "无法满足")
UNCONFIRMED_MARKERS = ("待本人确认", "尚未由本人确认", "需本人确认", "待确认", "未确认", "尚未确认", "出勤", "到岗")
MAJOR_MARKERS = ("核心", "必须", "必需", "全流程", "技能", "经验", "职责", "熟练", "精通", "学历", "毕业", "年限", "语言")


def normalized(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def non_negative_number(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是非负数字") from exc
    if number < 0:
        raise ValueError(f"{label} 必须是非负数字")
    return number


def classify_legacy_gap(gap: str) -> tuple[str, str]:
    """Conservatively migrate existing agent-authored gap text; explicit conflict wins."""
    if any(marker in gap for marker in CRITICAL_MARKERS):
        return "critical", "现有语义评估明确记录了个人资料与岗位资格要求的冲突"
    if any(marker in gap for marker in UNCONFIRMED_MARKERS):
        return "unconfirmed", "现有语义评估记录了尚需本人确认的出勤、到岗或资格条件"
    if any(marker in gap for marker in MAJOR_MARKERS):
        return "major", "现有语义评估记录了岗位核心能力、职责或经验证据缺口"
    return "minor", "现有语义评估记录了一般领域、偏好或作品证据缺口"


def gap_records(assessment: dict[str, Any]) -> list[dict[str, str]]:
    """Prefer explicit per-gap review; migrate legacy gaps only when no review exists."""
    if "gap_assessments" in assessment:
        raw_records = assessment.get("gap_assessments") or []
        if not isinstance(raw_records, list):
            raise ValueError("语义评估 gap_assessments 必须是数组")
        records = []
        for index, item in enumerate(raw_records, 1):
            if not isinstance(item, dict):
                raise ValueError(f"第 {index} 项 gap_assessments 必须是对象")
            gap = str(item.get("gap") or "").strip()
            requirement = str(item.get("requirement") or "").strip()
            rationale = str(item.get("rationale") or "").strip()
            severity = str(item.get("severity") or "").strip()
            if not gap or not requirement or not rationale:
                raise ValueError(f"第 {index} 项缺口必须填写 gap、requirement 和 rationale")
            if severity not in SEVERITY_LABELS:
                raise ValueError(f"第 {index} 项缺口 severity 必须是 critical／major／minor／unconfirmed")
            records.append({
                "gap": gap,
                "requirement": requirement,
                "rationale": rationale,
                "severity": severity,
                "source": "explicit_gap_assessment",
            })
        return records

    records = []
    for raw_gap in assessment.get("gaps") or []:
        gap = str(raw_gap).strip()
        if not gap:
            continue
        severity, rationale = classify_legacy_gap(gap)
        records.append({
            "gap": gap,
            "requirement": "现有完整 JD 语义评估中已对照的岗位要求",
            "rationale": rationale,
            "severity": severity,
            "source": "legacy_gap_classification",
        })
    return records


def evaluate_gap_penalty(assessment: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Return a positive deduction and auditable details; the caller subtracts it once."""
    config = dict(DEFAULT_CONFIG)
    config.update(profile.get("gap_scoring") or {})
    if config.get("enabled", True) is False:
        return {"penalty": 0.0, "raw_penalty": 0.0, "max_penalty": 0.0, "details": []}
    maximum = non_negative_number(config.get("max_penalty", 20), "gap_scoring.max_penalty")
    configured_weights = dict(DEFAULT_CONFIG["severity_weights"])
    configured_weights.update(config.get("severity_weights") or {})
    weights = {
        severity: non_negative_number(configured_weights.get(severity), f"gap_scoring.severity_weights.{severity}")
        for severity in SEVERITY_LABELS
    }

    details = []
    seen = set()
    raw_total = 0.0
    applied_total = 0.0
    for record in gap_records(assessment):
        identity = normalized(record["gap"])
        if not identity or identity in seen:
            continue
        seen.add(identity)
        severity = record["severity"]
        raw_score = weights[severity]
        raw_total += raw_score
        applied = min(raw_score, max(0.0, maximum - applied_total))
        applied_total += applied
        details.append({
            **record,
            "severity_label": SEVERITY_LABELS[severity],
            "raw_score": round(raw_score, 2),
            "score": round(applied, 2),
        })
    return {
        "penalty": round(applied_total, 2),
        "raw_penalty": round(raw_total, 2),
        "max_penalty": round(maximum, 2),
        "details": details,
    }
