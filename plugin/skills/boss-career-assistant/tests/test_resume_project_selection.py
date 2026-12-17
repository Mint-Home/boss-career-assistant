#!/usr/bin/env python3
from __future__ import annotations

import copy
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


routing = load("resume_routing")
rcp = load("resume_content_plan")

FILM_JOB = {
    "job_id": "film-job",
    "channel": "pc_web",
    "title": "数据策略实习生（Caption）",
    "company": "示例公司",
    "description": "面向影视编导、编剧、导演、摄影与动画背景，要求理解视听语言并细致拆解视频画面。",
}
PLAIN_JOB = {
    "job_id": "plain-job",
    "channel": "pc_web",
    "title": "Unity 开发实习生",
    "company": "示例公司",
    "description": "使用 Unity 完成交互原型、系统程序与调试。",
}
KNOWN_PROJECTS = [
    "纪录片《示例纪录片》",
    "动画短片《示例动画》",
    "虚拟生态场景",
    "模拟经营示例项目",
    "叙事解谜示例项目",
    "实体交互模拟器",
    "程序化场景工具",
]
PROFILE = {
    "project_preferences": {
        "film_projects": ["剧情短片《示例剧情片》", "动画短片《示例动画》"],
    }
}


def make_plan(job):
    projects = []
    for index, name in enumerate(KNOWN_PROJECTS[:4]):
        projects.append({
            "name": name,
            "date": "2024｜项目实践",
            "project_kind": "film" if index < 2 else "development",
            "items": [
                f"<b>动作{index + 1}：</b>完成与岗位相关的真实内容拆解和制作交付。",
                f"<b>方法{index + 1}：</b>依据项目资料组织画面、文字与执行细节。",
                f"<b>验证{index + 1}：</b>检查实际成果并记录需要继续改进的问题。",
            ],
            "tags": ["真实项目"],
            "evidence": f"projects.md「{name}」",
        })
    return {
        "channel": job["channel"],
        "job_id": job["job_id"],
        "plan_version": 2,
        "focus": "依据完整 JD 组织真实项目证据",
        "section4": {
            "title": "补充优势",
            "mode": "advantages",
            "differentiation": "第四板块只补充项目经历之外的协作与表达能力。",
            "items": [
                "<b>表达：</b>具备跨团队需求沟通和清晰文字表达实践。",
                "<b>协作：</b>能够对齐制作要求并跟进具体执行进度。",
                "<b>复盘：</b>会记录问题与反馈，不把未证实经验写入简历。",
            ],
            "evidence": "master.md「实习与项目协作」",
        },
        "projects": projects,
        "jd_fingerprint": rcp.jd_fingerprint(job),
    }


def make_expanded_plan(job):
    plan = make_plan(job)
    plan["plan_version"] = 3
    fifth = copy.deepcopy(plan["projects"][-1])
    fifth["name"] = KNOWN_PROJECTS[4]
    fifth["evidence"] = f"projects.md「{KNOWN_PROJECTS[4]}」"
    plan["projects"].append(fifth)
    for index, project in enumerate(plan["projects"]):
        project["items"] = project["items"][:2 if index < 2 else 1]
    plan["other_projects"] = [
        {
            "name": KNOWN_PROJECTS[5],
            "meta": "VR 实体交互原型｜2025",
            "project_kind": "development",
            "description": "完成实体输入与虚拟场景之间的交互映射。",
            "evidence": f"projects.md「{KNOWN_PROJECTS[5]}」",
        },
        {
            "name": KNOWN_PROJECTS[6],
            "meta": "Houdini＋UE 工具｜2024",
            "project_kind": "development",
            "description": "完成路径生成与自动地形材质的工具实践。",
            "evidence": f"projects.md「{KNOWN_PROJECTS[6]}」",
        },
    ]
    return plan


def strategy_for(job):
    return {
        "mode": "advantages",
        "gameCompany": False,
        "aiSkillRequired": False,
        "projectSelection": routing.project_selection_strategy(job, PROFILE),
    }


class ResumeProjectSelectionTests(unittest.TestCase):
    def test_caption_film_jd_enables_up_to_two_film_projects(self):
        strategy = routing.project_selection_strategy(FILM_JOB, PROFILE)
        self.assertTrue(strategy["filmRelated"])
        self.assertEqual(strategy["maxFilmProjects"], 2)
        self.assertIn("caption", strategy["evidence"])
        self.assertEqual(strategy["preferredFilmProjects"][0], "剧情短片《示例剧情片》")

    def test_two_film_projects_validate(self):
        plan = make_plan(FILM_JOB)
        validated = rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))
        self.assertEqual(sum(item.get("project_kind") == "film" for item in validated["projects"]), 2)

    def test_three_film_projects_are_rejected(self):
        plan = make_plan(FILM_JOB)
        plan["projects"][2]["project_kind"] = "film"
        with self.assertRaisesRegex(ValueError, "最多选配 2 个影视项目"):
            rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))

    def test_film_marker_is_rejected_for_non_film_job(self):
        plan = make_plan(PLAIN_JOB)
        with self.assertRaisesRegex(ValueError, "非影视方向岗位"):
            rcp.validate_plan(plan, PLAIN_JOB, KNOWN_PROJECTS, strategy_for(PLAIN_JOB))

    def test_existing_unmarked_plans_remain_compatible(self):
        plan = make_plan(PLAIN_JOB)
        for project in plan["projects"]:
            project.pop("project_kind")
        validated = rcp.validate_plan(plan, PLAIN_JOB, KNOWN_PROJECTS, strategy_for(PLAIN_JOB))
        self.assertEqual(len(validated["projects"]), 4)


class ResumeExpandedProjectTests(unittest.TestCase):
    def test_five_main_projects_and_two_other_projects_validate(self):
        plan = make_expanded_plan(FILM_JOB)
        validated = rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))
        self.assertEqual(len(validated["projects"]), 5)
        self.assertEqual(len(validated["other_projects"]), 2)
        self.assertEqual(sum(len(project["items"]) for project in validated["projects"]), 7)

    def test_other_project_cannot_duplicate_main_project(self):
        plan = make_expanded_plan(FILM_JOB)
        plan["other_projects"][0]["name"] = plan["projects"][0]["name"]
        with self.assertRaisesRegex(ValueError, "重复"):
            rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))

    def test_secondary_main_project_is_kept_brief(self):
        plan = make_expanded_plan(FILM_JOB)
        project = plan["projects"][4]
        project["items"] = [project["items"][0]] * 3
        with self.assertRaisesRegex(ValueError, "最多 2 条要点"):
            rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))

    def test_other_projects_require_expanded_plan_version(self):
        plan = make_plan(FILM_JOB)
        plan["other_projects"] = make_expanded_plan(FILM_JOB)["other_projects"]
        with self.assertRaisesRegex(ValueError, "plan_version=3"):
            rcp.validate_plan(plan, FILM_JOB, KNOWN_PROJECTS, strategy_for(FILM_JOB))


if __name__ == "__main__":
    unittest.main()
