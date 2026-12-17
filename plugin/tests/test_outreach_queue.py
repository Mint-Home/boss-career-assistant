import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "outreach_queue.py"
SPEC = importlib.util.spec_from_file_location("outreach_queue", MODULE_PATH)
outreach_queue = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(outreach_queue)


class OutreachQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        self.data = self.workspace / "boss-career-data"
        self.data.mkdir()
        self.write("profile.json", {"auto_favorite": {"minimum_score": 60}, "outreach": {"enabled": False, "minimum_score": 60}})
        self.recommendation = {
            "job_id": "real-job", "title": "交互设计师", "company": "示例公司", "score": 60,
            "recommended": True, "eligible": True, "semantic_status": "complete",
        }
        self.write("recommendations.json", [self.recommendation])
        self.png = self.data / "resume.png"
        self.png.write_bytes(b"png")
        self.greeting = self.data / "greeting.txt"
        self.greeting.write_text("您好，作品集：https://design.example.com/", encoding="utf-8")
        self.pdf = self.data / "resume.pdf"
        self.pdf.write_bytes(b"pdf")
        self.resume = {
            "job_id": "real-job", "png": str(self.png), "pdf": str(self.pdf), "greeting": str(self.greeting),
            "validation": {"docxGatePassed": True, "pdfInspectPassed": True, "visualReviewed": True},
        }
        self.write("resume-generation-manifest.mobile_app.json", {"generated": [self.resume]})
        self.write("job-chat-status.json", {"jobs": {"real-job": {
            "job_id": "real-job", "status": "uncontacted", "identityVerified": True,
            "checkedAt": "2026-11-27T00:00:00+00:00", "evidence": "完整消息列表无此岗且详情为立即沟通",
            "locator": {"successfulSearches": [{"query": "交互设计师", "city": "上海", "listCompany": "示例公司"}]},
        }}})

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        (self.data / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def statuses(self):
        result = outreach_queue.build_queue(self.workspace)
        return result, result["items"][0]["status"]

    def test_ready_requires_all_verified_evidence(self):
        result, status = self.statuses()
        self.assertEqual(status, "ready")
        self.assertFalse(result["persistentOutreachEnabled"])
        self.assertEqual(result["items"][0]["job_number"], "J000001")
        self.assertEqual(result["items"][0]["locator"]["successfulSearches"][0]["query"], "交互设计师")
        self.assertIn("当次明确授权", result["items"][0]["authorization"])

    def test_same_company_history_is_not_job_specific_opt_out(self):
        self.write("chat-history.json", [{"company": "示例公司", "interaction_type": "有交换"}])
        _, status = self.statuses()
        self.assertEqual(status, "ready")

    def test_job_specific_contact_is_skipped(self):
        self.write("job-chat-status.json", {"jobs": {"real-job": {"job_id": "real-job", "status": "contacted"}}})
        _, status = self.statuses()
        self.assertEqual(status, "already_contacted")

    def test_unknown_chat_fails_closed(self):
        self.write("job-chat-status.json", {"jobs": {}})
        _, status = self.statuses()
        self.assertEqual(status, "unknown")

    def test_missing_visual_review_fails_closed(self):
        self.resume["validation"]["visualReviewed"] = False
        self.write("resume-generation-manifest.mobile_app.json", {"generated": [self.resume]})
        _, status = self.statuses()
        self.assertEqual(status, "needs_resume")

    def test_previous_complete_send_is_not_repeated(self):
        self.write("outreach-results.json", {"jobs": {"real-job": {"pngSent": True, "greetingSent": True, "pdfSent": True}}})
        result, status = self.statuses()
        self.assertEqual(status, "already_sent")
        self.assertEqual(result["requiredComponents"], ["png", "greeting", "pdf"])

    def test_missing_pdf_artifact_and_partial_history_fail_closed(self):
        self.pdf.unlink()
        _, status = self.statuses()
        self.assertEqual(status, "needs_resume")
        self.pdf.write_bytes(b"pdf")
        self.write("outreach-results.json", {"jobs": {"real-job": {"pngSent": True, "greetingSent": True}}})
        result, status = self.statuses()
        self.assertEqual(status, "partial")
        self.assertEqual(result["items"][0]["missingComponents"], ["pdf"])

    def test_below_sixty_is_excluded(self):
        self.recommendation["score"] = 59.5
        self.write("recommendations.json", [self.recommendation])
        _, status = self.statuses()
        self.assertEqual(status, "excluded")

    def test_stale_ready_recommendation_cannot_bypass_latest_salary_policy(self):
        self.write("profile.json", {
            "auto_favorite": {"minimum_score": 60},
            "outreach": {"enabled": False, "minimum_score": 60},
            "salary_policy": {"non_intern_min_salary_k": 10},
        })
        self.write("jobs.json", [{
            "job_id": "real-job", "title": "交互设计师", "company": "示例公司", "salary": "5-8K",
        }])
        result, status = self.statuses()
        self.assertEqual(status, "excluded")
        self.assertTrue(result["items"][0]["salaryPolicyBlocked"])
        self.assertIn("低于 10K 投递下限", result["items"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
