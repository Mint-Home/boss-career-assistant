import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN / "skills" / "boss-career-assistant" / "scripts"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pipeline = load_module("daily_pipeline", SCRIPTS / "daily_pipeline.py")
greeting = load_module("greeting", SCRIPTS / "greeting.py")


class DailyPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.root = self.workspace / "boss-career-data"
        (self.root / "pc-channel").mkdir(parents=True)
        self.job = {
            "job_id": "real-job-1",
            "title": "XR 交互设计师",
            "company": "真实公司",
            "description": "负责 XR 交互设计、Unity 原型与用户测试。",
            "url": "https://www.zhipin.com/job_detail/real-job-1.html?ka=search",
        }
        (self.root / "jobs.json").write_text(json.dumps([self.job], ensure_ascii=False), encoding="utf-8")
        recommendation = {
            "job_id": "real-job-1", "title": self.job["title"], "company": self.job["company"],
            "recommended": True, "eligible": True, "semantic_status": "complete", "score": 82,
        }
        (self.root / "recommendations.json").write_text(json.dumps([recommendation]), encoding="utf-8")
        (self.root / "pc-channel" / "recommendations-current.json").write_text("[]", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def write_stages(self, stages):
        payload = {"jobs": [{"job_id": job_id, "stage": stage} for job_id, stage in stages.items()]}
        (self.root / "recommendation-archive.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_only_unstarted_complete_recommendation_enters_resume_queue(self):
        self.write_stages({"real-job-1": "未推进"})
        result = pipeline.daily_resume_queue(self.workspace)
        self.assertEqual(result["queueCount"], 1)
        self.assertEqual(result["byChannel"], {"pc_web": 0, "mobile_app": 1})
        self.assertEqual(result["items"][0]["job_id"], "real-job-1")

    def test_every_advanced_stage_is_excluded(self):
        for stage in ("已制作简历", "已投递简历", "待回复", "已回复"):
            with self.subTest(stage=stage):
                self.write_stages({"real-job-1": stage})
                result = pipeline.daily_resume_queue(self.workspace)
                self.assertEqual(result["queueCount"], 0)
                self.assertEqual(result["excludedStageCount"], 1)

    def test_incomplete_semantics_never_enters_queue(self):
        recommendations = json.loads((self.root / "recommendations.json").read_text(encoding="utf-8"))
        recommendations[0]["semantic_status"] = "missing"
        (self.root / "recommendations.json").write_text(json.dumps(recommendations), encoding="utf-8")
        result = pipeline.daily_resume_queue(self.workspace)
        self.assertEqual(result["queueCount"], 0)

    def test_pc_import_rejects_empty_or_truncated_jd_without_writing(self):
        source = self.workspace / "invalid.json"
        source.write_text(json.dumps([dict(self.job, description="")]), encoding="utf-8")
        result = pipeline.import_pc_jobs(self.workspace, source)
        self.assertFalse(result["ok"])
        self.assertFalse((self.root / "pc-channel" / "jobs-current.json").exists())
        source.write_text(json.dumps([dict(self.job, truncated=True)]), encoding="utf-8")
        self.assertFalse(pipeline.import_pc_jobs(self.workspace, source)["ok"])

    def test_pc_import_preserves_old_jobs_and_merges_channels(self):
        old = dict(self.job, job_id="old-real-job", title="旧岗位", channels=["mobile_app"], sources=["boss_mobile"])
        (self.root / "jobs.json").write_text(json.dumps([old], ensure_ascii=False), encoding="utf-8")
        current = self.root / "pc-channel" / "jobs-current.json"
        current.write_text(json.dumps([dict(old, channels=["pc_web"])]), encoding="utf-8")
        source = self.workspace / "valid.json"
        source.write_text(json.dumps([self.job]), encoding="utf-8")
        result = pipeline.import_pc_jobs(self.workspace, source)
        self.assertTrue(result["ok"])
        self.assertEqual(result["currentJobCount"], 2)
        self.assertEqual(result["addedCount"], 1)
        merged = json.loads((self.root / "jobs.json").read_text(encoding="utf-8"))
        self.assertEqual({item["job_id"] for item in merged}, {"old-real-job", "real-job-1"})
        imported = next(item for item in merged if item["job_id"] == "real-job-1")
        self.assertEqual(imported["url"], "https://www.zhipin.com/job_detail/real-job-1.html")

    def test_mobile_prepare_deduplicates_real_ids_and_merges_sources(self):
        mobile = self.root / "mobile-channel"
        mobile.mkdir()
        first = dict(self.job, source="boss_mobile_keyword_search", query="XR 交互")
        second = dict(self.job, source="boss_mobile_recommendation_feed", query=None)
        (mobile / "detailed-jobs.json").write_text(json.dumps([first, second], ensure_ascii=False), encoding="utf-8")
        result = pipeline.prepare_mobile_import(self.workspace)
        self.assertTrue(result["ok"])
        self.assertEqual(result["sourceRecords"], 2)
        self.assertEqual(result["records"], 1)
        saved = json.loads((mobile / "import-ready.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["channels"], ["mobile_app"])
        self.assertIn("boss_mobile_recommendation_feed", saved[0]["sources"])

    def test_greeting_uses_local_candidate_profile_and_selected_portfolio(self):
        projects = [{"name": "VR 示例项目", "date": "2026｜个人项目｜VR 交互设计、Unity 开发"}]
        profile = {"candidate": {"greeting": {
            "background": "我这边是交互设计相关硕士",
            "strengths": {"engine_template": "具备 {engines} 原型实践"},
        }}}
        text = greeting.compose_greeting(
            self.job, {"matched_keywords": ["XR"], "matched_skills": ["Unity"]},
            "https://design.example.com/", projects, profile=profile,
        )
        self.assertIn("我这边是交互设计相关硕士", text)
        self.assertIn("https://design.example.com/", text)
        self.assertLessEqual(len(text), 320)
        with self.assertRaises(ValueError):
            greeting.compose_greeting(self.job, {}, "invalid", projects, profile=profile)


if __name__ == "__main__":
    unittest.main()
