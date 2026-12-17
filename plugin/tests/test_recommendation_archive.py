import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "recommendation_archive.py"
SPEC = importlib.util.spec_from_file_location("recommendation_archive", MODULE_PATH)
archive_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive_module)


class RecommendationArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.root = self.workspace / "boss-career-data"
        self.root.mkdir(parents=True)
        self.job = {
            "job_id": "real-job-1",
            "title": "XR 交互设计师",
            "company": "真实公司",
            "url": "https://example.invalid/real-job-1",
            "location": "上海",
            "score": 82,
            "recommended": True,
            "eligible": True,
            "semantic_status": "complete",
            "channel": "mobile_app",
        }

    def tearDown(self):
        self.temporary.cleanup()

    def record(self, job_id="real-job-1"):
        archive = archive_module.load_archive(self.workspace)
        return next(item for item in archive["jobs"] if item["job_id"] == job_id)

    def test_missing_old_job_in_second_round_is_preserved(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job, dict(self.job, job_id="real-job-2")])
        result = archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        self.assertEqual(result["totalCount"], 2)
        self.assertEqual(result["addedCount"], 0)
        self.assertEqual(self.record("real-job-2")["recommendation_count"], 1)

    def test_same_job_merges_channels_without_losing_scores(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        archive_module.sync_recommendations(self.workspace, "pc_web", [dict(self.job, channel="pc_web", score=91)])
        record = self.record()
        self.assertEqual(record["channels"], ["mobile_app", "pc_web"])
        self.assertEqual(record["channel_states"]["mobile_app"]["score"], 82)
        self.assertEqual(record["channel_states"]["pc_web"]["score"], 91)
        self.assertEqual(record["recommendation_count"], 2)

    def test_gap_penalty_is_preserved_in_channel_archive(self):
        job = dict(self.job, score=77, score_before_gap_penalty=82, gap_penalty=5, gap_penalty_details=[{
            "gap": "核心技能缺口", "severity": "major", "score": 4,
        }, {
            "gap": "一般领域缺口", "severity": "minor", "score": 1,
        }])
        archive_module.sync_recommendations(self.workspace, "mobile_app", [job])
        state = self.record()["channel_states"]["mobile_app"]
        self.assertEqual(state["score_before_gap_penalty"], 82)
        self.assertEqual(state["gap_penalty"], 5)
        self.assertEqual(len(state["gap_penalty_details"]), 2)
        self.assertEqual(state["score"], 77)

    def test_empty_fake_id_and_invalid_stage_are_rejected(self):
        with self.assertRaises(ValueError):
            archive_module.sync_recommendations(self.workspace, "mobile_app", [dict(self.job, job_id="")])
        with self.assertRaises(ValueError):
            archive_module.sync_recommendations(self.workspace, "mobile_app", [dict(self.job, job_id="fake-1")])
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        with self.assertRaises(ValueError):
            archive_module.set_stage(self.workspace, "real-job-1", "已沟通", "非法阶段")

    def test_existing_docx_and_real_applied_map_to_stages(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job, dict(self.job, job_id="real-job-2")])
        output = self.root / "outputs" / "mobile_app" / "真实公司-XR 交互设计师"
        output.mkdir(parents=True)
        docx = output / "候选人_XR 交互设计师.docx"
        docx.write_bytes(b"docx")
        (self.root / "resume-generation-manifest.mobile_app.json").write_text(json.dumps({"generated": [{"job_id": "real-job-1", "docx": str(docx)}]}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        self.assertEqual(self.record()["stage"], "已制作简历")
        # 同公司同名但不同 job_id 不得继承另一岗位的目录和阶段。
        self.assertEqual(self.record("real-job-2")["stage"], "未推进")
        self.assertIsNone(self.record("real-job-2")["resume_outputs"]["mobile_app"]["docx"])
        (self.root / "account-jobs.json").write_text(json.dumps({"applied": [{"job_id": "real-job-1", "applied": True, "status_evidence": "已投递列表"}]}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        self.assertEqual(self.record()["stage"], "已投递简历")

    def test_only_delivered_resume_png_counts_as_applied(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        results = self.root / "outreach-results.json"
        results.write_text(json.dumps({"jobs": {"real-job-1": {"greetingSent": True, "pngSent": False}}}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        self.assertEqual(self.record()["stage"], "未推进")
        results.write_text(json.dumps({"jobs": {"real-job-1": {
            "greetingSent": True, "pngSent": True, "pngEvidence": "真实会话图片消息已送达",
        }}}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        self.assertEqual(self.record()["stage"], "已投递简历")
        self.assertIn("真实会话图片消息已送达", self.record()["stage_evidence"])

    def test_delivered_pdf_response_counts_as_applied_without_png_or_greeting(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        results = self.root / "outreach-results.json"
        results.write_text(json.dumps({"jobs": {"real-job-1": {
            "pdfSent": True,
            "pngSent": False,
            "greetingSent": False,
            "evidence": {"pdfDelivery": {
                "completionBasis": "recipient_request_response_status",
            }},
        }}}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        self.assertEqual(self.record()["stage"], "已投递简历")
        self.assertIn("recipient_request_response_status", self.record()["stage_evidence"])

    def test_manual_reply_stages_are_not_downgraded(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        for stage in ("待回复", "已回复"):
            archive_module.set_stage(self.workspace, "real-job-1", stage, "用户确认的真实记录")
            archive_module.refresh_stages(self.workspace)
            self.assertEqual(self.record()["stage"], stage)
            self.assertEqual(self.record()["stage_source"], "manual")

    def test_resume_outputs_include_all_delivery_files_when_present(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        output = self.root / "outputs" / "mobile_app" / "真实公司-XR 交互设计师"
        output.mkdir(parents=True)
        for name in ("候选人_XR 交互设计师.html", "候选人_XR 交互设计师.docx", "候选人_XR 交互设计师.pdf", "候选人_XR 交互设计师.png", "匹配摘要.md", "打招呼语.txt"):
            (output / name).write_bytes(b"test")
        (self.root / "resume-generation-manifest.mobile_app.json").write_text(json.dumps({"generated": [{"job_id": "real-job-1", "docx": str(output / "候选人_XR 交互设计师.docx")}]}), encoding="utf-8")
        archive_module.refresh_stages(self.workspace)
        outputs = self.record()["resume_outputs"]["mobile_app"]
        self.assertTrue(all(outputs.get(kind) for kind in ("html", "docx", "pdf", "png", "summary", "greeting")))

    def test_output_paths_always_include_channel(self):
        archive_module.sync_recommendations(self.workspace, "mobile_app", [self.job])
        archive_module.sync_recommendations(self.workspace, "pc_web", [dict(self.job, channel="pc_web")])
        record = self.record()
        for channel in ("mobile_app", "pc_web"):
            output_dir = Path(record["channel_states"][channel]["output_dir"])
            self.assertEqual(output_dir.parent.name, channel)
            self.assertEqual(output_dir.parent.parent.name, "outputs")


if __name__ == "__main__":
    unittest.main()
