#!/usr/bin/env python3
"""Parse the canonical HTML resume template into a shared cross-format design contract."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from bs4 import BeautifulSoup

EXPECTED_STRUCTURE = ["education", "projects", "columns", "highlights", "skills"]


def _rule(css: str, selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]+)\}", css)
    if not match:
        raise ValueError(f"主模板缺少设计规则：{selector}")
    return match.group(1)


def _declaration(rule: str, name: str) -> str:
    match = re.search(r"(?:^|;)\s*" + re.escape(name) + r"\s*:\s*([^;]+)", rule)
    if not match:
        raise ValueError(f"主模板缺少 CSS 属性：{name}")
    return match.group(1).strip()


def _number(value: str, unit: str) -> float:
    if value.strip() == "0":
        return 0.0
    match = re.fullmatch(r"(-?\d+(?:\.\d+)?)" + re.escape(unit), value.strip())
    if not match:
        raise ValueError(f"无法解析设计数值：{value}")
    return float(match.group(1))


def _pt(css: str, selector: str, prop: str = "font-size") -> float:
    return _number(_declaration(_rule(css, selector), prop), "pt")


def _mm(value: str) -> float:
    return _number(value, "mm")


def _font_size_contract(css: str) -> dict[str, float]:
    selectors = {
        "body": "body",
        "contact": ".h-info",
        "name": ".h-name h1",
        "sectionTitle": ".sec-title .t",
        "sectionIndex": ".sec-title .idx",
        "projectTitle": ".proj-head .p-name",
        "projectDate": ".proj-head .p-date",
        "projectTag": ".p-tags span",
        "projectBullet": ".proj li",
        "otherTitle": ".other-title",
        "otherBody": ".other-projects p",
        "marker": ".proj li::before",
        "miniTitle": ".mini-head .m-name",
        "miniDate": ".mini-head .m-date",
        "miniBody": ".mini-sub",
        "skillTag": ".skill-wrap span",
        "certificate": ".cert-line",
    }
    return {key: _pt(css, selector) for key, selector in selectors.items()}


def load_contract(template_path: Path) -> dict[str, Any]:
    template_path = template_path.resolve()
    raw = template_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(raw, "html.parser")
    if soup.style is None:
        raise ValueError("主模板缺少内联 style，无法生成跨格式设计契约")
    css = soup.style.string or ""
    root = _rule(css, ":root")
    palette = {key: _declaration(root, f"--{key}") for key in ("ink", "sub", "faint", "cyber", "cyber-dim", "line", "chip")}
    palette["chipLine"] = _declaration(_rule(css, ".p-tags span"), "border").split()[-1]
    palette = {key.replace("-", "_"): value for key, value in palette.items()}

    page_rule = _rule(css, ".page")
    page_size = _declaration(_rule(css, "@page"), "size")
    size_match = re.fullmatch(r"A4", page_size)
    if not size_match:
        raise ValueError("当前契约只接受主模板的 A4 页面")
    padding = [_mm(value) for value in _declaration(page_rule, "padding").split()]
    if len(padding) != 4:
        raise ValueError("主模板 padding 必须依次写明上、右、下、左四个 mm 数值")
    body_rule = _rule(css, "body")
    body_fonts = [item.strip().strip('"\'') for item in _declaration(body_rule, "font-family").split(",")]
    marker_rule = _rule(css, ".proj li::before")
    marker = _declaration(marker_rule, "content").strip().strip('"\'')

    contract: dict[str, Any] = {
        "version": 1,
        "templateSha256": hashlib.sha256(template_path.read_bytes()).hexdigest(),
        "page": {
            "widthMm": 210.0,
            "heightMm": 297.0,
            "paddingMm": {"top": padding[0], "right": padding[1], "bottom": padding[2], "left": padding[3]},
        },
        "palette": palette,
        "typography": {
            "fontSizesPt": _font_size_contract(css),
            "bodyLineHeight": _number(_declaration(body_rule, "line-height"), "") if re.fullmatch(r"\d+(?:\.\d+)?", _declaration(body_rule, "line-height")) else 1.4,
            "contactLineHeight": _number(_declaration(_rule(css, ".h-info"), "line-height"), ""),
            "otherBodyLineHeight": _number(_declaration(_rule(css, ".other-projects p"), "line-height"), ""),
            "nameLetterSpacingPt": _pt(css, ".h-name h1", "letter-spacing"),
            "sectionTitleLetterSpacingPt": _pt(css, ".sec-title .t", "letter-spacing"),
            "bodyFontFamily": body_fonts,
            "monoFontFamily": [item.strip().strip('"\'') for item in _declaration(_rule(css, ".mono"), "font-family").split(",")],
        },
        "spacingPt": {
            "headerPaddingBottom": _pt(css, ".header", "padding-bottom"),
            "headerMarginBottom": _pt(css, ".header", "margin-bottom"),
            "sectionMarginBottom": _pt(css, ".sec", "margin-bottom"),
            "sectionTitleMarginBottom": _pt(css, ".sec-title", "margin-bottom"),
            "sectionGap": _pt(css, ".sec-title", "gap"),
            "sectionIndexPaddingLeft": _number(_declaration(_rule(css, ".sec-title .idx"), "padding").split()[3], "pt"),
            "sectionIndexPaddingRight": _number(_declaration(_rule(css, ".sec-title .idx"), "padding").split()[1], "pt"),
            "sectionIndexPaddingY": _number(_declaration(_rule(css, ".sec-title .idx"), "padding").split()[0], "pt"),
            "projectMarginBottom": _pt(css, ".proj", "margin-bottom"),
            "projectPaddingLeft": _pt(css, ".proj", "padding-left"),
            "projectListPaddingLeft": _pt(css, ".proj ul", "padding-left"),
            "bulletPaddingLeft": _pt(css, ".proj li", "padding-left"),
            "bulletMarginBottom": _pt(css, ".proj li", "margin-bottom"),
            "otherProjectMarginTop": _pt(css, ".other-projects", "margin-top"),
            "otherTitleMarginBottom": _pt(css, ".other-title", "margin-bottom"),
            "miniBulletMarginBottom": _pt(css, ".mini-detail li", "margin-bottom"),
            "projectTagVerticalMargin": _number(_declaration(_rule(css, ".p-tags"), "margin").split()[0], "pt"),
            "projectTagGap": _pt(css, ".p-tags span", "margin-right"),
            "projectTagPaddingX": _number(_declaration(_rule(css, ".p-tags span"), "padding").split()[1], "pt"),
            "projectTagPaddingY": _number(_declaration(_rule(css, ".p-tags span"), "padding").split()[0], "pt"),
            "projectTagOuterBottom": _pt(css, ".p-tags span", "margin-bottom"),
            "skillTagGap": _pt(css, ".skill-wrap", "gap"),
            "skillTagPaddingX": _number(_declaration(_rule(css, ".skill-wrap span"), "padding").split()[1], "pt"),
            "skillTagPaddingY": _number(_declaration(_rule(css, ".skill-wrap span"), "padding").split()[0], "pt"),
            "skillWrapMarginBottom": _pt(css, ".skill-wrap", "margin-bottom"),
            "skillLabelMarginBottom": _pt(css, ".cert-line", "margin-bottom"),
            "gridGap": _pt(css, ".grid2", "gap"),
        },
        "borderPt": {
            "header": _number(_declaration(_rule(css, ".header"), "border-bottom").split()[0], "pt"),
            "project": _number(_declaration(_rule(css, ".proj"), "border-left").split()[0], "pt"),
            "sectionRule": _number(_declaration(_rule(css, ".sec-title .rule"), "height").split()[0], "pt"),
            "tag": _number(_declaration(_rule(css, ".p-tags span"), "border").split()[0], "pt"),
        },
        "shapePt": {
            "headerAccentWidth": _pt(css, ".header::before", "width"),
            "sectionIndexCut": float(re.search(r"calc\(100%\s*-\s*(\d+(?:\.\d+)?)pt\)", _declaration(_rule(css, ".sec-title .idx"), "clip-path")).group(1)),
            "tagCut": float(re.search(r"calc\(100%\s*-\s*(\d+(?:\.\d+)?)pt\)", _declaration(_rule(css, ".p-tags span"), "clip-path")).group(1)),
            "sectionRuleEnd": _pt(css, ".sec-title .rule::after", "width"),
            "projectAccentHeight": _pt(css, ".proj::before", "height"),
        },
        "marker": marker,
        "sectionOrder": EXPECTED_STRUCTURE,
    }
    canonical = json.dumps(contract, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    contract["contractSha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return contract


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "assets" / "resume-template.html"
    print(json.dumps(load_contract(path), ensure_ascii=False, indent=2))
