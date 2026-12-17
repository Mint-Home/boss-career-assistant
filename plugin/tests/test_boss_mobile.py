import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


assistant_data = load_module("assistant_data", SCRIPTS / "assistant_data.py")
boss_mobile = load_module("boss_mobile", SCRIPTS / "boss_mobile.py")


class MobileChannelTests(unittest.TestCase):
    def test_status_is_honest_when_adb_is_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            result = boss_mobile.mobile_status(workspace, str(workspace / "missing-adb.exe"))
            self.assertEqual(result["status"], "adb_not_found")
            self.assertFalse(result["adbFound"])
            self.assertTrue(result["readOnly"])
            self.assertTrue((workspace / "boss-career-data" / "mobile-channel.json").exists())

    def test_ui_snapshot_parser_keeps_visible_accessibility_nodes(self):
        nodes = boss_mobile.parse_ui_nodes("""<hierarchy><node text='交互设计师' resource-id='job_title' bounds='[0,0][100,40]' clickable='true' enabled='true'/><node text='' resource-id='' content-desc='公司名'/></hierarchy>""")
        self.assertEqual(len(nodes), 2)
        self.assertEqual(nodes[0]["text"], "交互设计师")
        self.assertEqual(nodes[0]["nodeId"], "n0")
        self.assertTrue(nodes[0]["clickable"])

    def test_import_merges_channels_without_duplicate_or_score_bonus(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            existing = {
                "job_id": "job-1", "title": "交互设计师", "company": "示例公司",
                "description": "PC 完整 JD", "location": "上海", "channel": "pc_web",
                "source": "boss_pc_web_search", "queries": ["交互设计"],
            }
            (root / "jobs.json").write_text(json.dumps([existing], ensure_ascii=False), encoding="utf-8")
            mobile_input = workspace / "mobile.json"
            mobile_input.write_text(json.dumps([
                {"job_id": "job-1", "title": "交互设计师", "company": "示例公司", "location": "上海", "source": "boss_mobile_expected_job_recommendations", "query": None, "expected_job": "视觉/交互设计"},
                {"url": "https://www.zhipin.com/job_detail/job-2.html?securityId=private", "title": "XR 交互设计", "company": "另一公司", "source": "boss_mobile_search", "query": "XR 交互"},
            ], ensure_ascii=False), encoding="utf-8")
            result = boss_mobile.import_mobile_jobs(workspace, mobile_input)
            self.assertTrue(result["ok"])
            self.assertEqual(result["addedCount"], 1)
            self.assertEqual(result["updatedCount"], 1)
            jobs = json.loads((root / "jobs.json").read_text(encoding="utf-8"))
            self.assertEqual(len(jobs), 2)
            self.assertEqual(jobs[0]["channels"], ["pc_web", "mobile_app"])
            self.assertEqual(jobs[0]["description"], "PC 完整 JD")
            self.assertEqual(jobs[1]["job_id"], "https://www.zhipin.com/job_detail/job-2.html")
            self.assertNotIn("securityId", jobs[1]["url"])
            profile = assistant_data.load_json(root / "profile.json")
            pc_score = assistant_data.score_job(existing, profile, [], None)
            merged_score = assistant_data.score_job(jobs[0], profile, [], None)
            self.assertEqual(pc_score["score"], merged_score["score"])
            self.assertEqual(merged_score["channels"], ["pc_web", "mobile_app"])

    def test_import_rejects_missing_real_identity(self):
        with self.assertRaisesRegex(ValueError, "真实 job_id"):
            boss_mobile.normalize_mobile_job({"title": "无 ID 岗位"}, "2026-11-24T00:00:00Z")

    def test_import_preserves_legacy_url_only_and_unidentified_records(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            legacy_url = "https://www.zhipin.com/job_detail/legacy.html?securityId=private"
            legacy_jobs = [
                {"title": "旧 URL 岗位", "url": legacy_url, "channel": "pc_web"},
                {"title": "无法识别但仍需保留的旧岗位", "company": "旧公司"},
            ]
            (root / "jobs.json").write_text(json.dumps(legacy_jobs, ensure_ascii=False), encoding="utf-8")
            mobile_input = workspace / "mobile.json"
            mobile_input.write_text(json.dumps([
                {"title": "旧 URL 岗位", "url": legacy_url, "source": "boss_mobile_app"},
                {"job_id": "new-job", "title": "新手机岗位", "source": "boss_mobile_app"},
            ], ensure_ascii=False), encoding="utf-8")
            result = boss_mobile.import_mobile_jobs(workspace, mobile_input)
            self.assertTrue(result["ok"])
            self.assertEqual(result["addedCount"], 1)
            self.assertEqual(result["updatedCount"], 1)
            self.assertEqual(result["mergedJobCount"], 3)
            jobs = json.loads((root / "jobs.json").read_text(encoding="utf-8"))
            self.assertEqual(jobs[0]["job_id"], "https://www.zhipin.com/job_detail/legacy.html")
            self.assertEqual(jobs[0]["channels"], ["pc_web", "mobile_app"])
            self.assertEqual(jobs[2]["title"], "无法识别但仍需保留的旧岗位")

    def test_mobile_plan_reuses_standard_discovery_without_pool_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            profile = assistant_data.load_json(root / "profile.json")
            profile["target_roles"] = ["交互设计"]
            profile["preferred_job_pool"] = [{"job_title": "Dataset Engineer", "related_roles": ["AI 数据"]}]
            assistant_data.save_json(root / "profile.json", profile)
            result = boss_mobile.mobile_plan(workspace)
            self.assertEqual(result["channel"], "mobile_app")
            self.assertFalse(result["preferredPoolInfluencesDiscovery"])
            self.assertEqual(result["searchQueue"][0]["query"], "交互设计")
            self.assertTrue(result["searchQueue"][1]["keywordless"])
            self.assertEqual(len(result["searchQueue"]), 2)


if __name__ == "__main__":
    unittest.main()
