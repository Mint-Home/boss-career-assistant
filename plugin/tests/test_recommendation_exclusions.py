#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugin" / "skills" / "boss-career-assistant" / "scripts"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


exclusions = load_module("recommendation_exclusions_test", SCRIPTS / "recommendation_exclusions.py")
assistant_data = load_module("recommendation_exclusions_assistant_data", SCRIPTS / "assistant_data.py")
daily_pipeline = load_module("recommendation_exclusions_daily_pipeline", SCRIPTS / "daily_pipeline.py")
outreach_queue = load_module("recommendation_exclusions_outreach_queue", SCRIPTS / "outreach_queue.py")
automation = load_module("recommendation_exclusions_dashboard", ROOT / "boss-career-automation" / "automation.py")


class RecommendationExclusionUnitTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.data = self.workspace / "boss-career-data"
        (self.data / "pc-channel").mkdir(parents=True)
        self.job = {
            "job_id": "job-excluded",
            "title": "视觉设计师",
            "company": "测试公司",
            "description": "使用 Figma 负责品牌视觉设计。",
            "location": "上海",
            "channel": "mobile_app",
            "channels": ["mobile_app"],
        }
        self.profile = {
            "target_roles": ["视觉设计师"],
            "target_keywords": ["品牌"],
            "skills": ["Figma"],
            "preferred_locations": ["上海"],
            "acceptable_locations": [],
            "excluded_keywords": [],
            "excluded_companies": [],
            "preferred_job_pool": [],
            "recommendation_exclusions": [{"job_id": self.job["job_id"], "title": self.job["title"], "company": self.job["company"]}],
            "auto_favorite": {"minimum_score": 60},
        }
        self.assessment = {
            "status": "complete", "skill_evidence": 20, "responsibilities": 20,
            "domain": 10, "experience": 10, "summary": "真实证据完整", "evidence": [], "gaps": [],
        }
        self.recommendation = {
            "job_id": self.job["job_id"], "title": self.job["title"], "company": self.job["company"],
            "recommended": True, "eligible": True, "semantic_status": "complete", "score": 90,
        }
        self.write("jobs.json", [self.job])
        self.write("recommendations.json", [self.recommendation])
        self.write("pc-channel/recommendations-current.json", [])
        self.write("recommendation-archive.json", {"jobs": [{"job_id": self.job["job_id"], "stage": "未推进"}]})

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, value):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def read(self, name):
        return json.loads((self.data / name).read_text(encoding="utf-8"))

    def test_score_preserves_eligibility_but_blocks_recommendation_and_restores(self):
        excluded = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertTrue(excluded["eligible"])
        self.assertTrue(excluded["recommendation_excluded"])
        self.assertFalse(excluded["recommended"])
        self.profile["recommendation_exclusions"] = []
        restored = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertFalse(restored["recommendation_excluded"])
        self.assertTrue(restored["recommended"])

    def test_stale_recommendation_cannot_enter_daily_or_outreach_queues(self):
        self.write("profile.json", self.profile)
        daily = daily_pipeline.daily_resume_queue(self.workspace)
        self.assertEqual(daily["queueCount"], 0)
        self.assertEqual(daily["excludedRecommendationCount"], 1)
        self.assertEqual(daily["excluded"][0]["status"], "excluded_recommendation")
        outreach = outreach_queue.build_queue(self.workspace)
        self.assertEqual(outreach["counts"]["ready"], 0)
        self.assertEqual(outreach["items"][0]["status"], "excluded")
        self.assertTrue(outreach["items"][0]["recommendationExcluded"])

    def test_existing_pending_queues_are_invalidated_without_losing_history(self):
        other = {"job_id": "other-job", "channel": "mobile_app", "status": "ready"}
        self.write("daily-resume-queue.json", {
            "queueCount": 2, "byChannel": {"pc_web": 0, "mobile_app": 2},
            "items": [{**self.recommendation, "channel": "mobile_app", "status": "ready"}, other], "excluded": [],
        })
        self.write("preferred-resume-queue.json", {"queue": [{"job_id": self.job["job_id"], "status": "ready", "existing_docx": ["保留.docx"]}]})
        self.write("outreach-queue.json", {"items": [
            {"job_id": self.job["job_id"], "status": "ready", "authorization": "仅当次授权"},
            {"job_id": self.job["job_id"], "status": "already_sent", "pngSent": True, "greetingSent": True},
        ]})
        manifest = {"generated": [{"job_id": self.job["job_id"], "png": "历史.png"}]}
        self.write("resume-generation-manifest.mobile_app.json", manifest)
        result = exclusions.invalidate_pending_queues(self.data, self.job["job_id"], self.job, "2026-11-30T10:00:00+08:00")
        self.assertEqual(result, {"dailyResume": 1, "preferredResume": 1, "outreach": 1})
        daily = self.read("daily-resume-queue.json")
        self.assertEqual(daily["queueCount"], 1)
        self.assertEqual(daily["items"], [other])
        self.assertEqual(daily["excludedRecommendationCount"], 1)
        preferred = self.read("preferred-resume-queue.json")
        self.assertEqual(preferred["readyCount"], 0)
        self.assertEqual(preferred["queue"][0]["existing_docx"], ["保留.docx"])
        outreach = self.read("outreach-queue.json")
        self.assertEqual(outreach["counts"]["ready"], 0)
        self.assertNotIn("authorization", outreach["items"][0])
        self.assertEqual(outreach["items"][1]["status"], "already_sent")
        self.assertTrue(outreach["items"][1]["pngSent"])
        self.assertEqual(self.read("resume-generation-manifest.mobile_app.json"), manifest)

    def test_set_exclusion_is_idempotent_and_reversible(self):
        profile = {"recommendation_exclusions": []}
        entry, status = exclusions.set_exclusion(profile, self.job, True, "2026-11-30T10:00:00+08:00")
        self.assertEqual(status, "excluded")
        _, duplicate = exclusions.set_exclusion(profile, self.job, True, "2026-11-30T10:01:00+08:00")
        self.assertEqual(duplicate, "exists")
        self.assertEqual(len(profile["recommendation_exclusions"]), 1)
        removed, restored = exclusions.set_exclusion(profile, self.job, False, "2026-11-30T10:02:00+08:00")
        self.assertEqual(restored, "restored")
        self.assertEqual(removed["job_id"], self.job["job_id"])
        self.assertEqual(profile["recommendation_exclusions"], [])
        with self.assertRaises(ValueError):
            exclusions.set_exclusion(profile, {"title": "无真实 ID"}, True, "2026-11-30T10:03:00+08:00")

    def test_private_resume_generator_checks_each_job_before_plan_or_output(self):
        source = (ROOT / "boss-career-data" / "generate_resumes.py").read_text(encoding="utf-8")
        gate = source.index("EXCLUSIONS.is_excluded")
        self.assertLess(gate, source.index("RCP.validate_plan", gate))
        self.assertLess(gate, source.index("directory.mkdir", gate))
        self.assertIn('"excluded": len(excluded)', source)

    def test_widget_exposes_exclude_and_restore_actions(self):
        html = (ROOT / "boss-career-ui" / "widget.html").read_text(encoding="utf-8")
        for expected in ("data-exclude-recommendation", "data-restore-recommendation", "exclude_recommendation", "restore_recommendation", "已移出推荐", "恢复推荐"):
            self.assertIn(expected, html)


class DashboardRecommendationExclusionTests(unittest.TestCase):
    def setUp(self):
        build_dir = ROOT / "boss-career-data" / "resume-build"
        build_dir.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="recommendation-exclusion-dashboard-", dir=build_dir)
        self.workspace = Path(self.temporary.name)
        self.data = self.workspace / "boss-career-data"
        self.data.mkdir()
        helper = self.workspace / "plugin" / "skills" / "boss-career-assistant" / "scripts"
        shutil.copytree(SCRIPTS, helper)
        self.job = {
            "job_id": "dashboard-job", "title": "视觉设计师", "company": "测试公司",
            "description": "使用 Figma 负责品牌视觉设计。", "location": "上海",
            "channel": "mobile_app", "channels": ["mobile_app"],
        }
        self.profile = {
            "target_roles": ["视觉设计师"], "target_keywords": ["品牌"], "skills": ["Figma"],
            "preferred_locations": ["上海"], "acceptable_locations": [], "preferred_job_pool": [],
            "recommendation_exclusions": [], "auto_favorite": {"minimum_score": 60},
        }
        self.assessment = {
            "status": "complete", "skill_evidence": 20, "responsibilities": 20,
            "domain": 10, "experience": 10, "summary": "真实证据完整", "evidence": [], "gaps": [],
        }
        self.write("profile.json", self.profile)
        self.write("jobs.json", [self.job])
        self.write("semantic-analysis.json", {"dashboard-job": self.assessment})
        self.write("recommendation-archive.json", {"jobs": [{"job_id": "dashboard-job", "stage": "未推进"}]})
        self.write("daily-resume-queue.json", {"queueCount": 1, "byChannel": {"pc_web": 0, "mobile_app": 1}, "items": [{"job_id": "dashboard-job", "channel": "mobile_app", "status": "ready"}], "excluded": []})
        self.write("outreach-queue.json", {"items": [{"job_id": "dashboard-job", "status": "ready", "authorization": "仅当次授权"}]})

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, value):
        (self.data / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def read(self, name):
        return json.loads((self.data / name).read_text(encoding="utf-8"))

    def operate(self, operation):
        return automation.run({"input": {"operation": operation, "job_id": "dashboard-job", "workspacePath": str(self.workspace)}})["artifact"]

    def test_dashboard_exclude_and_restore_round_trip(self):
        excluded = self.operate("exclude_recommendation")
        self.assertEqual(excluded["recommendations"], [])
        self.assertEqual(excluded["recommendationAction"]["status"], "excluded")
        self.assertEqual(excluded["excludedRecommendations"][0]["job_id"], "dashboard-job")
        self.assertEqual(len(self.read("profile.json")["recommendation_exclusions"]), 1)
        scored = self.read("recommendations.json")[0]
        self.assertTrue(scored["eligible"])
        self.assertFalse(scored["recommended"])
        self.assertTrue(scored["recommendation_excluded"])
        self.assertEqual(self.read("daily-resume-queue.json")["queueCount"], 0)
        self.assertEqual(self.read("outreach-queue.json")["items"][0]["status"], "excluded")
        self.assertIn("保留", excluded["summary"])

        restored = self.operate("restore_recommendation")
        self.assertEqual(restored["recommendationAction"]["status"], "restored")
        self.assertEqual(restored["excludedRecommendations"], [])
        self.assertEqual(len(restored["recommendations"]), 1)
        self.assertTrue(restored["recommendations"][0]["recommended"])
        self.assertEqual(self.read("profile.json")["recommendation_exclusions"], [])
        # 恢复不伪造 ready；等待下次真实建队。
        self.assertEqual(self.read("daily-resume-queue.json")["queueCount"], 0)


if __name__ == "__main__":
    unittest.main()
