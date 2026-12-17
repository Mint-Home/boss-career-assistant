import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import assistant_data
import mobile_run_state


class MobileRunStateTests(unittest.TestCase):
    def make_workspace(self, directory):
        workspace = Path(directory)
        assistant_data.init_data(workspace)
        profile_path = workspace / "boss-career-data" / "profile.json"
        profile = assistant_data.load_json(profile_path)
        profile["target_roles"] = ["Unity开发工程师", "游戏系统策划"]
        assistant_data.save_json(profile_path, profile)
        return workspace

    def test_partial_run_is_explicit_and_resume_preserves_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = self.make_workspace(directory)
            started = mobile_run_state.start_run(workspace)
            self.assertEqual(started["summary"]["sourceCount"], 4)
            mobile_run_state.update_source(
                workspace,
                "recommended_feed",
                "completed",
                counts={"visibleCount": 4, "expandedCount": 1, "importedCount": 1},
            )
            mobile_run_state.update_source(
                workspace,
                "keyword:Unity开发工程师",
                "blocked",
                error="keyword_readback_mismatch",
            )
            summary = mobile_run_state.current_run_summary(workspace)
            self.assertEqual(summary["overallStatus"], "partial")
            self.assertTrue(summary["isPartial"])
            self.assertIn("keyword:Unity开发工程师", summary["nextSources"])
            self.assertNotIn("recommended_feed", summary["nextSources"])

            resumed = mobile_run_state.start_run(workspace, resume=True)
            self.assertTrue(resumed["resumed"])
            source = next(item for item in resumed["run"]["sources"] if item["sourceKey"] == "recommended_feed")
            self.assertEqual(source["status"], "completed")
            self.assertEqual(source["visibleCount"], 4)

    def test_import_deduplicates_ids_and_completes_expected_children(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = self.make_workspace(directory)
            mobile_run_state.start_run(workspace)
            job = {
                "job_id": "job-1",
                "title": "系统策划",
                "query": None,
                "expected_job": "前端/移动开发",
                "source": "boss_mobile_expected_job_recommendations",
            }
            mobile_run_state.record_imported_jobs(workspace, [job])
            mobile_run_state.record_imported_jobs(workspace, [job])
            run = assistant_data.load_json(mobile_run_state.run_state_path(workspace))
            source = next(item for item in run["sources"] if item["sourceKey"] == "expected:前端/移动开发")
            self.assertEqual(source["importedCount"], 1)
            self.assertEqual(source["importedJobIds"], ["job-1"])
            self.assertEqual(source["status"], "in_progress")

            for item in run["sources"]:
                if item["sourceKey"] not in {"expected_jobs", "expected:前端/移动开发"}:
                    mobile_run_state.update_source(workspace, item["sourceKey"], "skipped", note="本轮用户指定不处理")
            mobile_run_state.update_source(workspace, "expected:前端/移动开发", "completed")
            mobile_run_state.update_source(workspace, "expected_jobs", "completed", note="全部真实期望岗位子来源已完成")
            self.assertEqual(mobile_run_state.current_run_summary(workspace)["overallStatus"], "completed")

    def test_skipped_requires_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = self.make_workspace(directory)
            mobile_run_state.start_run(workspace)
            with self.assertRaisesRegex(ValueError, "必须记录原因"):
                mobile_run_state.update_source(workspace, "recommended_feed", "skipped")

    def test_new_run_archives_previous_state(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = self.make_workspace(directory)
            first = mobile_run_state.start_run(workspace)
            second = mobile_run_state.start_run(workspace)
            self.assertNotEqual(first["run"]["runId"], second["run"]["runId"])
            history = workspace / "boss-career-data" / "mobile-channel" / "run-history" / f"{first['run']['runId']}.json"
            self.assertTrue(history.exists())
            archived = json.loads(history.read_text(encoding="utf-8"))
            self.assertEqual(archived["runId"], first["run"]["runId"])


if __name__ == "__main__":
    unittest.main()
