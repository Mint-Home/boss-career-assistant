#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

from bs4 import BeautifulSoup
from jinja2 import Environment, StrictUndefined

PLUGIN = Path(__file__).resolve().parents[1]
SKILL = PLUGIN / "skills" / "boss-career-assistant"
sys.path.insert(0, str(SKILL / "scripts"))

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DESIGN = load_module("build_resume_design", SKILL / "scripts" / "build_resume_design.py")
ROUTING = load_module("resume_routing", SKILL / "scripts" / "resume_routing.py")
PDF = load_module("render_resume_pdf", SKILL / "scripts" / "render_resume_pdf.py")
CONTENT_PLAN = load_module("resume_content_plan", SKILL / "scripts" / "resume_content_plan.py")


def sample_data():
    return {
        "name": "测试姓名",
        "intent": "测试岗位｜测试公司",
        "contact_lines": ["电话与邮箱", "出生年月与作品集", "B站入口"],
        "sections": [
            {"type": "education", "title": "教育背景", "education": [
                {"school": "学校 A", "date": "2025–2026", "details": "硕士"},
                {"school": "学校 B", "date": "2018–2022", "details": "学士"},
            ]},
            {"type": "projects", "title": "项目开发经历", "projects": [
                {"name": f"项目 {index}", "date": "2026", "tags": ["交互"], "items": [
                    "<b>设计：</b>真实行动、方法与交付", "<b>原型：</b>真实功能与验证", "<b>协作：</b>真实推进与迭代",
                ]}
                for index in range(4)
            ]},
            {"type": "columns", "title": "实习 × 活动经历", "columns": [
                {"title": "实习", "items": ["真实实习"]}, {"title": "活动", "items": ["真实活动"]},
            ]},
            {"type": "highlights", "title": "岗位匹配优势", "items": [
                "<b>AI：</b>真实工具链", "<b>协作：</b>真实团队证据", "<b>优势：</b>真实岗位证据",
            ]},
            {"type": "skills", "title": "技能栈", "groups": [{"label": "软件技能", "tags": ["Figma"]}], "certificates": "真实证书"},
        ],
    }


class ResumeTemplateTests(unittest.TestCase):
    def render(self, data):
        env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
        env.globals["raise"] = lambda message: (_ for _ in ()).throw(ValueError(message))
        template = (SKILL / "assets" / "resume-template.html").read_text(encoding="utf-8")
        return env.from_string(template).render(**data)

    def test_fixed_five_section_order(self):
        data = sample_data()
        self.assertEqual(DESIGN.validate_data(data), [])
        html = self.render(data)
        soup, _ = DESIGN.validate_html(html)
        self.assertEqual(
            [node.get_text(strip=True) for node in soup.select(".sec-title .t")],
            ["教育背景", "项目开发经历", "实习 × 活动经历", "岗位匹配优势", "技能栈"],
        )
        self.assertIsNone(soup.select_one(".h-intent"))
        self.assertEqual(len(soup.select(".h-info > div")), 3)

    def test_chinese_tags_use_cjk_font_and_ascii_tags_use_mono(self):
        PDF.MONO = "ResumeMono"
        self.assertEqual(PDF.Chips.font_for("Unity"), "ResumeMono")
        self.assertEqual(PDF.Chips.font_for("交互方案"), PDF.FONT)
        self.assertEqual(PDF.Chips.font_for("技术策划／PCG 技术美术"), PDF.FONT)

    def test_portfolio_routing_uses_only_local_profile_urls(self):
        profile = {"portfolio_links": {
            "技术类岗位（含游戏公司）": "https://design.example.com/",
            "游戏公司非技术岗位": "https://games.example.com/",
            "非游戏公司设计类岗位": "https://design.example.com/",
        }}
        design = "https://design.example.com/"
        game = "https://games.example.com/"
        cases = [
            ({"company": "示例游戏", "title": "技术美术（PCG）", "description": "游戏"}, design),
            ({"company": "示例游戏", "title": "校招-游戏项目管理", "description": "Unity"}, game),
            ({"company": "示例互动娱乐", "title": "【2027校招】游戏策划"}, game),
            ({"company": "示例科技", "title": "3D技术美术｜技术开发方向"}, design),
            ({"company": "示例电商", "title": "AI产品经理培训生", "description": "游戏化设计"}, design),
            ({"company": "腾讯", "title": "腾讯游戏——AI 游戏产品运营实习生"}, game),
            ({"company": "腾讯", "title": "3D AIGC产品经理（深圳）"}, design),
        ]
        for job, expected in cases:
            with self.subTest(job=job):
                self.assertEqual(ROUTING.choose_portfolio(job, profile), expected)
        legacy_profile = {"portfolio_routing": {"game_company_non_technical_roles": "https://legacy-games.example.com/"}}
        self.assertEqual(
            ROUTING.choose_portfolio({"company": "示例游戏", "title": "游戏项目管理"}, legacy_profile),
            "https://legacy-games.example.com/",
        )
        with self.assertRaisesRegex(ValueError, "portfolio_links"):
            ROUTING.choose_portfolio({"company": "示例游戏", "title": "游戏策划"})

    def test_section4_strategy_prioritizes_gameplay_ai_and_cross_advantages(self):
        cases = [
            ({"company": "米哈游", "title": "游戏策划", "description": "负责系统与关卡设计。"}, "games"),
            ({"company": "Shopee", "title": "产品经理", "description": "要求熟悉大模型与 AI 工作流。"}, "ai"),
            ({"company": "米哈游", "title": "AI 游戏策划", "description": "使用 ComfyUI 搭建内容生产流程。"}, "combined"),
            ({"company": "真实公司", "title": "XR 交互设计师", "description": "负责交互原型与用户测试。"}, "advantages"),
            ({"company": "米哈游", "title": " gameplay 开发", "description": "实现 AI 对手与状态机。"}, "games"),
        ]
        for job, expected in cases:
            with self.subTest(job=job):
                self.assertEqual(ROUTING.section4_strategy(job)["mode"], expected)

    def test_new_content_plan_enforces_section4_strategy_and_no_duplicate_bullets(self):
        job = {"job_id": "real-2", "title": "游戏策划", "company": "米哈游", "description": "负责系统、关卡与玩法设计。"}
        section4_item = "<b>玩家：</b>Steam《示例策略游戏》，持续分析多系统耦合。"
        plan = {
            "plan_version": 2,
            "channel": "mobile_app", "job_id": "real-2", "jd_fingerprint": CONTENT_PLAN.jd_fingerprint(job),
            "focus": "系统设计与真实玩家理解",
            "section4": {
                "title": "相关游玩经历", "mode": "games",
                "differentiation": "仅补充玩家视角与平台经历，不重复项目开发过程。",
                "items": [section4_item, "<b>动作：</b>Steam《示例动作游戏》，完成多种结局。", "<b>卡牌：</b>《示例卡牌游戏》，关注构筑策略。"],
                "evidence": ["gaming-experience.md"],
            },
            "projects": [
                {"name": name, "tags": ["Unity"], "items": [
                    "<b>设计：</b>真实项目动作、方法与交付", "<b>实现：</b>真实项目功能、工具与验证", "<b>协作：</b>真实项目推进、规范与迭代",
                ], "evidence": ["projects.md"]}
                for name in ("项目 A", "项目 B", "项目 C", "项目 D")
            ],
        }
        strategy = ROUTING.section4_strategy(job)
        known = {"项目 A", "项目 B", "项目 C", "项目 D"}
        self.assertEqual(CONTENT_PLAN.validate_plan(plan, job, known, strategy), plan)
        plan["section4"]["mode"] = "advantages"
        with self.assertRaisesRegex(ValueError, "games"):
            CONTENT_PLAN.validate_plan(plan, job, known, strategy)
        plan["section4"]["mode"] = "games"
        plan["projects"][0]["items"][0] = section4_item.replace("玩家：", "项目：")
        with self.assertRaisesRegex(ValueError, "项目开发经历重复"):
            CONTENT_PLAN.validate_plan(plan, job, known, strategy)

    def test_three_project_legacy_data_is_rejected(self):
        data = sample_data()
        projects = data["sections"][1]["projects"]
        data["sections"][1]["projects"] = projects[:3]
        with self.assertRaisesRegex(ValueError, "exactly 4"):
            DESIGN.validate_data(data)

    def test_old_highlight_first_structure_is_rejected(self):
        data = sample_data()
        data["sections"] = [data["sections"][3], data["sections"][1], data["sections"][2], data["sections"][0], data["sections"][4]]
        with self.assertRaisesRegex(ValueError, "Section order"):
            DESIGN.validate_data(data)

    def test_dynamic_fourth_section_and_exact_bullet_counts(self):
        data = sample_data()
        data["sections"][3]["title"] = "AI 实践与游戏理解"
        self.assertEqual(DESIGN.validate_data(data), [])
        data["sections"][3]["title"] = "教育背景"
        with self.assertRaisesRegex(ValueError, "must not duplicate"):
            DESIGN.validate_data(data)
        data = sample_data()
        data["sections"][1]["projects"][0]["items"] = data["sections"][1]["projects"][0]["items"][:2]
        with self.assertRaisesRegex(ValueError, "exactly 3"):
            DESIGN.validate_data(data)

    def test_content_plan_requires_current_jd_and_four_known_projects(self):
        job = {"job_id": "real-1", "title": "XR 交互", "company": "真实公司", "description": "负责 XR 交互、Unity 原型与用户测试。"}
        plan = {
            "channel": "mobile_app", "job_id": "real-1", "jd_fingerprint": CONTENT_PLAN.jd_fingerprint(job),
            "focus": "interaction",
            "section4": {"title": "岗位匹配优势", "mode": "advantages", "items": [
                "<b>交互：</b>真实 VR 交互设计与原型验证", "<b>开发：</b>真实 Unity 项目架构与实现", "<b>测试：</b>真实用户测试与迭代证据",
            ], "evidence": ["projects.md"]},
            "projects": [
                {"name": name, "tags": ["Unity"], "items": [
                    "<b>设计：</b>真实项目动作、方法与交付", "<b>实现：</b>真实项目功能、工具与验证", "<b>协作：</b>真实项目推进、规范与迭代",
                ], "evidence": ["projects.md"]}
                for name in ("项目 A", "项目 B", "项目 C", "项目 D")
            ],
        }
        self.assertEqual(CONTENT_PLAN.validate_plan(plan, job, {"项目 A", "项目 B", "项目 C", "项目 D"}), plan)
        changed = dict(job, description=job["description"] + "JD 已更新。")
        with self.assertRaisesRegex(ValueError, "JD 已变化"):
            CONTENT_PLAN.validate_plan(plan, changed, {"项目 A", "项目 B", "项目 C", "项目 D"})
        plan["projects"][0]["name"] = "虚构项目"
        with self.assertRaisesRegex(ValueError, "不在真实项目库"):
            CONTENT_PLAN.validate_plan(plan, job, {"项目 A", "项目 B", "项目 C", "项目 D"})

    def test_template_keeps_reference_metrics_and_has_no_private_data(self):
        template = (SKILL / "assets" / "resume-template.html").read_text(encoding="utf-8")
        for marker in ("width: 210mm; height: 297mm", "padding: 11mm 13mm 10mm 13mm", "font-size: 8.6pt", "line-height: 1.5", "margin-bottom: 12pt", "--cyber: #00a8b5"):
            self.assertIn(marker, template)
        for placeholder_value in ("示例姓名", "13800000000", "Example_User", "candidate@example.com"):
            self.assertNotIn(placeholder_value, template)

    def test_neutral_example_preserves_the_complete_visual_layout(self):
        template = BeautifulSoup(
            (SKILL / "assets" / "resume-template.html").read_text(encoding="utf-8"), "html.parser",
        )
        example = BeautifulSoup(
            (SKILL / "assets" / "resume-template.example.html").read_text(encoding="utf-8"), "html.parser",
        )
        self.assertEqual(template.style.get_text(), example.style.get_text())
        self.assertEqual(len(example.select("section.sec")), 5)
        self.assertEqual(len(example.select("article.proj")), 5)
        self.assertEqual(len(example.select(".other-projects .other-item")), 2)
        self.assertEqual(len(example.select(".h-info > div")), 3)
        self.assertIn("完全虚构的中性示例", str(example))
        DESIGN.validate_html(str(example))


if __name__ == "__main__":
    unittest.main()
