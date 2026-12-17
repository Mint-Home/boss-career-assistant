#!/usr/bin/env python3
"""Render and statically validate the neutral fixed single-page resume template."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from bs4 import BeautifulSoup
from jinja2 import Environment, StrictUndefined, UndefinedError
from resume_design_contract import load_contract

EXPECTED_STRUCTURE = ["education", "projects", "columns", "highlights", "skills"]
EXPECTED_TITLES = ["教育背景", "项目开发经历", "实习 × 活动经历", None, "技能栈"]


def fail(message: str) -> None:
    raise ValueError(message)


def validate_data(data: dict) -> list[str]:
    for key in ("name", "intent", "contact_lines", "sections"):
        if not data.get(key):
            fail(f"Missing required field: {key}")
    if not isinstance(data["contact_lines"], list) or len(data["contact_lines"]) != 3:
        fail("contact_lines must contain the reference header's three lines")
    sections = data["sections"]
    if len(sections) != 5:
        fail("The fixed resume template requires exactly five sections")
    kinds = [section.get("type") for section in sections]
    if kinds != EXPECTED_STRUCTURE:
        fail(f"Section order must be {EXPECTED_STRUCTURE}, got {kinds}")
    titles = [section.get("title") for section in sections]
    for index, expected in enumerate(EXPECTED_TITLES):
        if expected is not None and titles[index] != expected:
            fail(f"Section {index + 1} title must be {expected}, got {titles[index]}")
    if not isinstance(titles[3], str) or not 2 <= len(titles[3].strip()) <= 24:
        fail("Section 4 needs a JD-specific title of 2–24 characters")
    if titles[3] in {title for title in EXPECTED_TITLES if title}:
        fail("Section 4 title must not duplicate another section")
    warnings = []
    for index, section in enumerate(sections, 1):
        kind = section.get("type")
        required = {"highlights": "items", "projects": "projects", "columns": "columns", "education": "education", "skills": "groups"}[kind]
        if not section.get(required):
            fail(f"Section {index}: missing non-empty {required}")
        if kind == "highlights" and len(section[required]) != 3:
            fail("The dynamic fourth section must contain exactly 3 evidence-based bullets")
        if kind == "projects":
            expanded = int(data.get("projectLayoutVersion", 1)) >= 2
            expected_count = 5 if expanded else 4
            if len(section[required]) != expected_count:
                fail(f"The project section must contain exactly {expected_count} real main projects")
            total_bullets = 0
            for p_index, project in enumerate(section[required], 1):
                for key in ("name", "date", "items"):
                    if not project.get(key):
                        fail(f"Section {index}, project {p_index}: missing {key}")
                bullet_count = len(project["items"])
                total_bullets += bullet_count
                if expanded:
                    maximum = 3 if p_index <= 2 else 2
                    if not 1 <= bullet_count <= maximum:
                        fail(f"{project['name']}: expanded project {p_index} allows 1–{maximum} JD-specific bullets")
                elif bullet_count != 3:
                    fail(f"{project['name']}: exactly 3 JD-specific bullets are required")
            if expanded and total_bullets > 10:
                fail("The five main projects may contain at most 10 bullets in total")
            other_projects = section.get("otherProjects") or []
            if expanded and len(other_projects) != 2:
                fail("The expanded project section requires exactly 2 brief other projects")
            if not expanded and other_projects:
                fail("Other projects require projectLayoutVersion=2")
            for other in other_projects:
                for key in ("name", "meta", "description"):
                    if not other.get(key):
                        fail(f"Other project is missing {key}")
        elif kind == "education" and len(section[required]) != 2:
            fail("The reference education section requires two entries")
        elif kind == "columns" and len(section[required]) != 2:
            fail("The reference experience section requires two columns")
    return warnings


def validate_html(html: str) -> tuple[BeautifulSoup, list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    if len(soup.select(".page")) != 1:
        fail("HTML must contain exactly one .page")
    titles = soup.select(".sec-title")
    indexes = [node.get_text(strip=True) for node in soup.select(".sec-title .idx")]
    expected = [f"{i:02d}" for i in range(1, len(indexes) + 1)]
    if indexes != expected:
        fail(f"Section numbers must be consecutive: {indexes}")
    kinds = [node.get("data-type") for node in soup.select("section.sec")]
    if kinds != EXPECTED_STRUCTURE:
        fail(f"Rendered section order differs from the fixed template: {kinds}")
    if soup.select_one(".h-intent"):
        fail("The reference header does not include a separate intent line")
    if soup.find("script") or soup.find("link", rel="stylesheet"):
        fail("Scripts and external stylesheets are not allowed")
    for image in soup.find_all("img"):
        if image.get("src", "").startswith(("http://", "https://")):
            fail("Remote images are not allowed")
    for anchor in soup.find_all("a", href=True):
        if not re.match(r"^https?://", anchor["href"]):
            fail(f"Portfolio links must be absolute HTTP(S): {anchor['href']}")
    text = soup.get_text("", strip=True)
    if re.search(r"\{\{|\}\}|TODO|待填写", text, re.I):
        fail("Unresolved template or placeholder text found")
    warnings = []
    if len(text) > 2700:
        warnings.append(f"Text length {len(text)} exceeds the reference density; render and inspect carefully")
    if len(titles) != len(soup.select("section.sec")):
        fail("Every section must have one numbered title")
    return soup, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    data = json.loads(args.data.read_text(encoding="utf-8"))
    template_path = Path(__file__).resolve().parents[1] / "assets" / "resume-template.html"
    design = load_contract(template_path)
    if "design" not in data:
        data["design"] = design
    elif data["design"].get("contractSha256") != design["contractSha256"]:
        fail(
            "简历数据的设计契约与当前主模板不一致："
            f"数据={data['design'].get('contractSha256')}，当前={design['contractSha256']}"
        )
    warnings = validate_data(data)
    env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
    env.globals["raise"] = lambda message: (_ for _ in ()).throw(ValueError(message))
    try:
        html = env.from_string(template_path.read_text(encoding="utf-8")).render(**data)
    except UndefinedError as exc:
        fail(f"Missing template data: {exc}")
    soup, html_warnings = validate_html(html)
    warnings.extend(html_warnings)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(html, encoding="utf-8")
    report = {
        "status": "ok", "output": str(args.output.resolve()) if args.output else None,
        "template": "中性五段式单页简历模板",
        "templatePath": str(template_path.resolve()),
        "templateSha256": hashlib.sha256(template_path.read_bytes()).hexdigest(),
        "designContractSha256": design["contractSha256"],
        "sections": len(soup.select("section.sec")),
        "sectionOrder": [node.get_text(strip=True) for node in soup.select(".sec-title .t")],
        "projects": len(soup.select("article.proj")),
        "characters": len(soup.get_text("", strip=True)), "warnings": warnings,
        "next": "Render PDF and inspect every page; static checks cannot detect overflow."
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
