#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


greeting = load("greeting")
routing = load("resume_routing")

PROFILE = {
    "candidate": {
        "greeting": {
            "background": "我这边是交互设计相关硕士",
            "film_background": "本科为数字媒体专业",
            "strengths": {
                "film": "具备剧本、分镜与视听内容拆解实践",
                "engine_template": "具备 {engines} 实时引擎及交互原型实践",
                "vr": "具备主流头显实践及 VR／AR 交互项目经验",
                "collaboration": "具备多人合作项目经验，承担过策划与项目管理工作",
                "ai": "使用示例 AI 工具辅助原型与内容生产，具备相关工作流实践",
            },
        }
    },
    "portfolio_links": {
        "技术类岗位（含游戏公司）": "https://design.example.com/",
        "游戏公司非技术岗位": "https://games.example.com/",
        "非游戏公司设计类岗位": "https://design.example.com/",
    },
}


def compose(job: dict, portfolio: str = "https://design.example.com/") -> str:
    return greeting.compose_greeting(job, {}, portfolio, [], profile=PROFILE)


class GreetingTests(unittest.TestCase):
    def test_never_uses_hr_name(self):
        text = compose({
            "title": "游戏策划",
            "company": "示例游戏",
            "hr_name": "陈女士",
            "description": "负责玩法设计。",
        }, "https://games.example.com/")
        self.assertTrue(text.startswith("您好，我这边是交互设计相关硕士"))
        self.assertNotIn("陈女士", text)
        self.assertNotIn("很感兴趣", text)
        self.assertNotIn("拥有", text)

    def test_film_background_only_for_film_jd(self):
        film = compose({
            "title": "数据策略实习生（Caption）",
            "company": "示例科技",
            "description": "要求影视编导背景，理解视听语言并细致拆解内容。",
        })
        plain = compose({
            "title": "交互设计实习生",
            "company": "示例科技",
            "description": "负责交互流程与需求整理。",
        })
        self.assertIn("本科为数字媒体专业", film)
        self.assertNotIn("本科为数字媒体专业", plain)

    def test_caption_uses_configured_film_evidence(self):
        text = compose({
            "title": "数据策略实习生（Caption）",
            "company": "示例科技",
            "description": "面向影视编导，要求文字表达、视听内容拆解和制作协作。",
        })
        for expected in ("剧本", "分镜", "视听内容拆解"):
            self.assertIn(expected, text)

    def test_unrelated_jd_does_not_add_unrequested_skills(self):
        text = compose({
            "title": "内容运营实习生",
            "company": "示例科技",
            "description": "负责资料整理与日常内容维护。",
        })
        for forbidden in ("数字媒体专业", "AI 工具", "头显", "Unity", "Unreal", "项目管理"):
            self.assertNotIn(forbidden, text)

    def test_ai_tools_only_when_jd_requests_ai(self):
        text = compose({
            "title": "AI 产品实习生",
            "company": "示例科技",
            "description": "要求了解 AI 工作流，能够使用工具辅助内容生产。",
        })
        self.assertIn("示例 AI 工具", text)
        self.assertIn("辅助原型与内容生产", text)

    def test_devices_and_teamwork_follow_jd(self):
        text = compose({
            "title": "VR 交互实习生",
            "company": "示例科技",
            "description": "要求熟悉 Quest、PICO，具备团队协作与项目管理能力。",
        })
        for expected in ("主流头显", "多人合作", "项目管理"):
            self.assertIn(expected, text)

    def test_game_company_technical_greeting_uses_game_site(self):
        job = {
            "title": "UE5 引擎开发工程师",
            "company": "示例游戏",
            "description": "使用 Unreal 完成引擎开发。",
        }
        self.assertEqual(routing.choose_portfolio(job, PROFILE), "https://design.example.com/")
        self.assertEqual(routing.choose_greeting_portfolio(job, PROFILE), "https://games.example.com/")
        self.assertIn("https://games.example.com/", compose(job, routing.choose_greeting_portfolio(job, PROFILE)))

    def test_non_game_company_uses_design_site(self):
        job = {"title": "交互设计师", "company": "示例科技", "description": "负责交互设计。"}
        self.assertEqual(routing.choose_greeting_portfolio(job, PROFILE), "https://design.example.com/")
        self.assertIn("https://design.example.com/", compose(job))

    def test_missing_profile_never_falls_back_to_someone_elses_background(self):
        with self.assertRaisesRegex(ValueError, "candidate.greeting.background"):
            greeting.compose_greeting(
                {"title": "交互设计师", "company": "示例科技"}, {}, "https://design.example.com/", [],
            )

    def test_greeting_stays_within_limit_without_project_requirement(self):
        text = compose({
            "title": "AI 游戏系统策划实习生",
            "company": "示例游戏",
            "description": "要求 Unity、Unreal、VR 设备、AI 工作流和团队协作能力。",
        }, "https://games.example.com/")
        self.assertLessEqual(len(text), 320)
        self.assertIn("期待进一步沟通", text)


if __name__ == "__main__":
    unittest.main()
