import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "job_pool.py"
SPEC = importlib.util.spec_from_file_location("job_pool", MODULE_PATH)
job_pool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(job_pool)


class JobPoolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.root = self.workspace / "boss-career-data"
        self.root.mkdir(parents=True)
        self.jobs = [
            {"job_id": "job-1", "job_number": "J000001", "title": "关卡策划", "company": "甲公司", "hr_name": "HR甲", "location": "上海", "description": "完整 JD 不应进入状态索引", "channels": ["mobile_app"]},
            {"job_id": "job-2", "job_number": "J000002", "title": "技术美术", "company": "乙公司", "channels": ["mobile_app", "pc_web"]},
            {"job_id": "job-3", "job_number": "J000003", "title": "旧推荐岗位", "company": "丙公司", "channels": ["mobile_app"]},
        ]
        self.write("jobs.json", self.jobs)
        self.write("job-registry.json", {"jobs": {job["job_id"]: {"job_number": job["job_number"], "title": job["title"], "company": job["company"]} for job in self.jobs}})
        self.write("recommendations.json", [
            self.recommendation("job-1", 90),
            self.recommendation("job-2", 70),
        ])
        (self.root / "pc-channel").mkdir()
        self.write("pc-channel/recommendations-current.json", [self.recommendation("job-2", 82, channel="pc_web")])
        self.write("recommendation-archive.json", {"jobs": [
            {"job_id": "job-1", "job_number": "J000001", "title": "关卡策划", "company": "甲公司", "stage": "已制作简历", "channels": ["mobile_app"], "channel_states": {"mobile_app": {"score": 88, "recommendation_count": 2}}, "recommendation_count": 2, "last_recommended_at": "2026-12-01T10:00:00+08:00"},
            {"job_id": "job-2", "job_number": "J000002", "title": "技术美术", "company": "乙公司", "stage": "未推进", "channels": ["mobile_app", "pc_web"], "channel_states": {"mobile_app": {"score": 70, "recommendation_count": 1}, "pc_web": {"score": 82, "recommendation_count": 3}}, "recommendation_count": 4},
            {"job_id": "job-3", "job_number": "J000003", "title": "旧推荐岗位", "company": "丙公司", "stage": "已回复", "channels": ["mobile_app"], "channel_states": {"mobile_app": {"score": 95, "recommendation_count": 4}}, "recommendation_count": 4},
        ]})
        self.write("job-chat-status.json", {"jobs": {
            "job-1": {"job_id": "job-1", "status": "uncontacted", "identityVerified": True, "checkedAt": "2026-12-01T10:01:00+08:00", "hr_name": "HR甲", "locator": {"query": "关卡策划", "city": "上海"}, "evidence": {"url": "https://example.invalid/job-1", "chatButton": "立即沟通"}},
        }})
        self.write("outreach-results.json", {"jobs": {}})
        self.write("outreach-queue.json", {"items": [{"job_id": "job-1", "status": "ready", "reason": "全部门槛通过"}]})
        self.write("profile.json", {"recommendation_exclusions": []})
        self.write("resume-generation-manifest.mobile_app.json", {"generated": [{"job_id": "job-1", "docx": "resume.docx", "png": "resume.png", "greeting": "greeting.txt", "validation": {"docxGatePassed": True, "pdfInspectPassed": True, "visualReviewed": True}}]})

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def recommendation(self, job_id, score, channel="mobile_app"):
        job = next(item for item in self.jobs if item["job_id"] == job_id)
        return {"job_id": job_id, "title": job["title"], "company": job["company"], "channel": channel, "score": score, "rule_score": 40, "semantic_score": 50, "base_score": score - 4, "related_role_bonus": 4, "large_company_bonus": 0, "gap_penalty": 0, "recommended": True, "eligible": True, "semantic_status": "complete"}

    def list_args(self, **overrides):
        values = {"scope": "current", "stage": None, "chat": None, "outreach": None, "queue": None, "semantic": None, "resume": None, "recommended": None, "eligible": None, "excluded": None, "min_score": None, "max_score": None, "channel": None, "company": None, "query": None, "sort": "score", "asc": False, "limit": 50, "offset": 0}
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_exact_lookup_merges_identity_status_and_resume_without_jd(self):
        with job_pool.JobPool(self.workspace) as pool:
            item = pool.get("J000001")
            self.assertEqual(item["job_id"], "job-1")
            self.assertEqual(item["outreach_status"], "ready")
            self.assertEqual(item["chat_status"], "uncontacted")
            self.assertTrue(item["identity_verified"])
            self.assertEqual(item["resume_status"], "validated", item)
            self.assertEqual(item["locator"]["query"], "关卡策划")
            self.assertNotIn("description", item)
            self.assertEqual(item["channel_states"][0]["png"], "resume.png")
            self.assertIsNone(pool.get("J999999"))

    def test_filters_summary_and_dual_channel_scores(self):
        with job_pool.JobPool(self.workspace) as pool:
            result = pool.list(self.list_args(min_score=60, recommended=True, company="乙"))
            self.assertEqual([item["job_id"] for item in result["items"]], ["job-2"], result)
            self.assertEqual(result["items"][0]["score"], 82)
            self.assertEqual(result["items"][0]["score_channel"], "pc_web")
            pc_only = pool.list(self.list_args(channel="pc_web"))
            self.assertEqual([item["job_id"] for item in pc_only["items"]], ["job-2"])
            summary = pool.summary()
            self.assertEqual(summary["counts"]["currentPool"], 2)
            self.assertEqual(summary["counts"]["archive"], 3)
            self.assertEqual(summary["counts"]["actionableOver60"], 2)
            self.assertEqual(summary["actionableOutreach"], {"not_queued": 1, "ready": 1})

    def test_archive_scope_preserves_old_job_and_query_escapes_wildcards(self):
        with job_pool.JobPool(self.workspace) as pool:
            old = pool.list(self.list_args(scope="archive", query="旧推荐"))
            self.assertEqual([item["job_id"] for item in old["items"]], ["job-3"])
            self.assertEqual(pool.list(self.list_args(query="100%"))["total"], 0)

    def test_source_change_auto_rebuilds_and_sent_overrides_stale_ready(self):
        sources = [relative for relative in job_pool.SOURCES.values() if (self.root / relative).exists()]
        before = {relative: (self.root / relative).read_bytes() for relative in sources}
        with job_pool.JobPool(self.workspace) as pool:
            self.assertTrue(pool.rebuilt)
        with job_pool.JobPool(self.workspace) as pool:
            self.assertFalse(pool.rebuilt)
            self.assertEqual(pool.get("job-1")["outreach_status"], "ready")
        self.write("outreach-results.json", {"jobs": {"job-1": {"job_id": "job-1", "pngSent": True, "greetingSent": True, "pdfSent": True, "pngSentAt": "2026-12-01T10:02:00+08:00", "greetingSentAt": "2026-12-01T10:03:00+08:00", "pdfSentAt": "2026-12-01T10:04:00+08:00"}}})
        with job_pool.JobPool(self.workspace) as pool:
            self.assertTrue(pool.rebuilt)
            item = pool.get("job-1")
            self.assertEqual(item["outreach_status"], "already_sent")
            self.assertTrue(item["png_sent"])
            self.assertTrue(item["greeting_sent"])
            self.assertTrue(item["pdf_sent"])
            self.assertEqual(item["queue_status"], "ready")
        after = {relative: (self.root / relative).read_bytes() for relative in sources}
        self.assertEqual(before.keys(), after.keys())
        for relative in sources:
            if relative == "outreach-results.json":
                continue
            self.assertEqual(before[relative], after[relative], relative)

    def test_exclusion_and_partial_delivery_have_explicit_states(self):
        self.write("profile.json", {"recommendation_exclusions": [{"job_id": "job-2", "title": "技术美术"}]})
        self.write("outreach-results.json", {"jobs": {"job-1": {"pngSent": True, "greetingSent": False}}})
        with job_pool.JobPool(self.workspace) as pool:
            self.assertEqual(pool.get("job-1")["outreach_status"], "partial_png")
            excluded = pool.get("job-2")
            self.assertTrue(excluded["recommendation_excluded"])
            self.assertFalse(excluded["recommended"])
            self.assertEqual(excluded["outreach_status"], "excluded")
            self.assertEqual(pool.summary()["counts"]["actionableOver60"], 1)


if __name__ == "__main__":
    unittest.main()
