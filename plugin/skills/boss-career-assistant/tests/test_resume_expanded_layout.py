#!/usr/bin/env python3
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
import sys
import unittest

from jinja2 import Environment, StrictUndefined

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


build = load("build_resume_design")


def project(index: int, bullets: int) -> dict:
    return {
        "name": f"真实项目 {index}",
        "date": "2026｜项目实践",
        "items": [f"<b>交付 {index}-{item}：</b>完成真实项目拆解、制作与结果验证。" for item in range(bullets)],
        "tags": ["真实证据"],
    }


def make_data() -> dict:
    return {
        "name": "版式测试",
        "intent": "项目版式验证",
        "projectLayoutVersion": 2,
        "contact_lines": ["电话与联系方式", "邮箱与联系方式", "作品与视频入口"],
        "sections": [
            {
                "type": "education",
                "title": "教育背景",
                "education": [
                    {"school": "学校一", "date": "2025–2026", "details": "专业与真实课程"},
                    {"school": "学校二", "date": "2018–2022", "details": "专业与真实课程"},
                ],
            },
            {
                "type": "projects",
                "title": "项目开发经历",
                "projects": [project(index, 2 if index <= 2 else 1) for index in range(1, 6)],
                "otherProjects": [
                    {"name": "其他真实项目一", "meta": "交互原型｜2025", "description": "完成实体输入与虚拟内容的交互映射。"},
                    {"name": "其他真实项目二", "meta": "工具实践｜2024", "description": "完成路径生成与自动材质的工具验证。"},
                ],
            },
            {
                "type": "columns",
                "title": "实习 × 活动经历",
                "columns": [
                    {"title": "经历一", "items": ["完成真实协作与项目指导。"]},
                    {"title": "经历二", "items": ["完成真实研究与媒介分析。"]},
                ],
            },
            {"type": "highlights", "title": "补充优势", "items": ["真实补充证据一。", "真实补充证据二。", "真实补充证据三。"]},
            {"type": "skills", "title": "技能栈", "groups": [{"label": "工具", "tags": ["Unity", "Figma"]}], "certificates": "真实证书与奖项"},
        ],
    }


class ResumeExpandedLayoutTests(unittest.TestCase):
    def test_expanded_data_and_html_have_five_main_and_two_other_projects(self):
        data = make_data()
        build.validate_data(data)
        template = SCRIPTS.parent / "assets" / "resume-template.html"
        env = Environment(undefined=StrictUndefined, autoescape=False)
        env.globals["raise"] = lambda message: (_ for _ in ()).throw(ValueError(message))
        html = env.from_string(template.read_text(encoding="utf-8")).render(**data)
        soup, _ = build.validate_html(html)
        self.assertEqual(len(soup.select("section[data-type='projects'] article.proj")), 5)
        self.assertEqual(len(soup.select(".other-projects")), 1)
        self.assertEqual(len(soup.select(".other-projects .other-item")), 2)

    def test_legacy_four_project_data_remains_valid(self):
        data = make_data()
        data["projectLayoutVersion"] = 1
        section = data["sections"][1]
        section["projects"] = [project(index, 3) for index in range(1, 5)]
        section["otherProjects"] = []
        build.validate_data(data)

    def test_expanded_layout_requires_other_projects(self):
        data = make_data()
        data["sections"][1]["otherProjects"] = []
        with self.assertRaisesRegex(ValueError, "exactly 2 brief other projects"):
            build.validate_data(data)

    def test_expanded_layout_rejects_extra_main_project(self):
        data = copy.deepcopy(make_data())
        data["sections"][1]["projects"].append(project(6, 1))
        with self.assertRaisesRegex(ValueError, "exactly 5 real main projects"):
            build.validate_data(data)


if __name__ == "__main__":
    unittest.main()
