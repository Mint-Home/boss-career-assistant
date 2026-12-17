import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cleanup = load_module("weekly_recommendation_cleanup", SCRIPTS / "weekly_recommendation_cleanup.py")
assistant_data = load_module("assistant_data_for_weekly_cleanup", SCRIPTS / "assistant_data.py")
CN = ZoneInfo("Asia/Shanghai")


class WeeklyRecommendationCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.root = self.workspace / "boss-career-data"
        (self.root / "pc-channel").mkdir(parents=True)
        (self.root / "outputs").mkdir()
        self.profile = {
            "target_roles": ["游戏策划"],
            "target_keywords": ["游戏"],
            "skills": ["Unity"],
            "preferred_locations": ["上海"],
            "acceptable_locations": [],
            "excluded_keywords": [],
            "excluded_companies": [],
            "preferred_job_pool": [],
            "auto_favorite": {"minimum_score": 60},
        }
        self.keep = {
            "job_id": "real-keep", "title": "游戏策划", "company": "交换公司", "hr_name": "王女士",
            "description": "负责游戏系统设计与 Unity 原型。", "location": "上海", "salary": "15-20K",
            "url": "https://www.zhipin.com/job_detail/real-keep.html",
            "channel": "mobile_app", "channels": ["mobile_app"],
            "mobile_captured_at": "2026-12-06T10:00:00+08:00",
        }
        self.remove = {
            "job_id": "real-remove", "title": "技术美术", "company": "普通公司", "hr_name": "李先生",
            "description": "负责游戏技术美术与 Unity 工具。", "location": "上海", "salary": "15-20K",
            "url": "https://www.zhipin.com/job_detail/real-remove.html",
            "channel": "mobile_app", "channels": ["mobile_app"],
            "mobile_captured_at": "2026-12-06T10:00:00+08:00",
        }
        self.exchange = {
            "company": "交换公司", "job_title": "游戏策划", "hr_name": "王女士", "job_id": "real-keep",
            "interaction_type": "有交换", "updated_at": "星期四",
        }
        self.write("profile.json", self.profile)
        self.write("chat-history.json", [])
        self.write("jobs.json", [self.keep, self.remove])
        self.write("semantic-analysis.json", {
            job["job_id"]: {
                "status": "complete", "skill_evidence": 20, "responsibilities": 20,
                "domain": 10, "experience": 10, "summary": "匹配", "evidence": ["项目"], "gaps": [],
            } for job in (self.keep, self.remove)
        })
        self.write("recommendations.json", [self.recommendation(self.keep), self.recommendation(self.remove)])
        self.write("pc-channel/recommendations-current.json", [self.recommendation(self.remove, "pc_web")])
        self.write("recommendation-archive.json", {"version": 1, "jobs": [
            {"job_id": "real-keep", "stage": "已回复"},
            {"job_id": "real-remove", "stage": "已投递简历"},
        ]})
        self.write("outreach-results.json", {"jobs": {"real-remove": {"pngSent": True, "greetingSent": True}}})
        (self.root / "outputs" / "resume.png").write_bytes(b"unchanged-resume")

    def tearDown(self):
        self.temporary.cleanup()

    def recommendation(self, job, channel="mobile_app"):
        return {
            **job, "channel": channel, "channels": [channel], "recommended": True,
            "eligible": True, "semantic_status": "complete", "score": 80,
        }

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def read(self, relative):
        return json.loads((self.root / relative).read_text(encoding="utf-8"))

    def payload(self, entries=None, **updates):
        return {
            "filterVerified": True, "startedAtTop": True, "emptyStateVerified": False,
            "entries": [self.exchange] if entries is None else entries,
            "captures": ["capture.json"], **updates,
        }

    def snapshot_private_evidence(self):
        files = ["recommendation-archive.json", "outreach-results.json"]
        result = {name: (self.root / name).read_bytes() for name in files}
        result["resume"] = (self.root / "outputs" / "resume.png").read_bytes()
        return result

    def test_before_next_sunday_defers_without_calling_phone_or_changing_jobs(self):
        before = (self.root / "recommendations.json").read_bytes()
        called = []
        result = cleanup.run_weekly_cleanup(
            self.workspace, apply=True, now=datetime(2026, 12, 6, 14, 0, tzinfo=CN),
            collector=lambda: called.append(True),
        )
        self.assertEqual(result["status"], "deferred")
        self.assertFalse(called)
        self.assertEqual((self.root / "recommendations.json").read_bytes(), before)
        self.assertEqual(self.read("chat-history.json"), [])
        self.assertEqual(self.read("profile.json"), self.profile)

    def test_apply_keeps_exchange_and_preserves_archive_resumes_and_send_evidence(self):
        evidence = self.snapshot_private_evidence()
        result = cleanup.run_weekly_cleanup(
            self.workspace, apply=True, now=datetime(2026, 12, 13, 14, 17, tzinfo=CN),
            collector=lambda: self.payload(),
        )
        self.assertTrue(result["ok"])
        self.assertEqual([item["job_id"] for item in self.read("recommendations.json")], ["real-keep"])
        self.assertEqual(self.read("pc-channel/recommendations-current.json"), [])
        self.assertEqual(result["retainedCount"], 1)
        self.assertEqual(result["removedCount"], 2)
        self.assertEqual(result["preferenceAddedCount"], 1)
        self.assertEqual(result["historyAddedCount"], 1)
        self.assertEqual(self.snapshot_private_evidence(), evidence)
        self.assertEqual(self.read("recommendation-cleanup-state.json")["jobs"]["real-remove"]["channels"], ["mobile_app", "pc_web"])

    def test_repeated_exchange_sync_does_not_duplicate_preference_or_history(self):
        now = datetime(2026, 12, 13, 14, 17, tzinfo=CN)
        cleanup.run_weekly_cleanup(self.workspace, apply=True, now=now, collector=lambda: self.payload())
        second = cleanup.run_weekly_cleanup(
            self.workspace, apply=True, now=now.replace(hour=15), collector=lambda: self.payload(),
        )
        self.assertEqual(second["preferenceAddedCount"], 0)
        self.assertEqual(second["historyAddedCount"], 0)
        self.assertEqual(len(self.read("chat-history.json")), 1)
        self.assertEqual(len(self.read("profile.json")["preferred_job_pool"]), 1)

    def test_filter_failure_empty_uncertainty_and_identity_ambiguity_fail_closed(self):
        original = (self.root / "recommendations.json").read_bytes()
        for payload in (
            self.payload(filterVerified=False),
            self.payload(startedAtTop=False),
            self.payload(entries=[], emptyStateVerified=False),
            self.payload(entries=[dict(self.exchange, interaction_type="仅沟通")]),
        ):
            with self.subTest(payload=payload):
                result = cleanup.run_weekly_cleanup(
                    self.workspace, apply=True, now=datetime(2026, 12, 13, 14, 17, tzinfo=CN),
                    collector=lambda payload=payload: payload,
                )
                self.assertEqual(result["status"], "blocked")
                self.assertEqual((self.root / "recommendations.json").read_bytes(), original)
        # 同公司同标题但 HR 不同，身份有歧义时保守保留而不是误删。
        self.write("recommendations.json", [self.recommendation(dict(self.keep, hr_name="不同 HR"))])
        ambiguous = cleanup.build_cleanup_plan(
            self.workspace, [dict(self.exchange, job_id="")], datetime(2026, 12, 13, 14, 17, tzinfo=CN),
        )
        self.assertEqual(ambiguous["retained"][0]["reason"], "exchange_identity_ambiguous_conservative_keep")

    def test_write_failure_rolls_back_every_modified_json(self):
        originals = {name: (self.root / name).read_bytes() for name in (
            "profile.json", "chat-history.json", "recommendations.json", "pc-channel/recommendations-current.json"
        )}
        real_save = cleanup.save_json

        def fail_on_recommendations(path, value):
            if Path(path).name == "recommendations.json":
                raise OSError("simulated write failure")
            return real_save(path, value)

        with patch.object(cleanup, "save_json", side_effect=fail_on_recommendations):
            result = cleanup.run_weekly_cleanup(
                self.workspace, apply=True, now=datetime(2026, 12, 13, 14, 17, tzinfo=CN),
                collector=lambda: self.payload(),
            )
        self.assertEqual(result["status"], "blocked")
        for name, content in originals.items():
            self.assertEqual((self.root / name).read_bytes(), content)
        self.assertFalse((self.root / "recommendation-cleanup-state.json").exists())

    def test_cleared_job_does_not_resurrect_until_genuinely_observed_again(self):
        result = cleanup.run_weekly_cleanup(
            self.workspace, apply=True, now=datetime(2026, 12, 13, 14, 17, tzinfo=CN),
            collector=lambda: self.payload(),
        )
        self.assertTrue(result["ok"])
        scored = assistant_data.score_jobs(self.workspace, None, None)
        self.assertEqual([item["job_id"] for item in scored["recommendations"]], ["real-keep"])
        self.assertEqual(scored["clearedSuppressedJobIds"], ["real-remove"])

        jobs = self.read("jobs.json")
        for job in jobs:
            if job["job_id"] == "real-remove":
                job["mobile_captured_at"] = "2026-12-14T04:05:00+08:00"
        self.write("jobs.json", jobs)
        rediscovered = assistant_data.score_jobs(self.workspace, None, None)
        self.assertEqual({item["job_id"] for item in rediscovered["recommendations"]}, {"real-keep", "real-remove"})
        self.assertEqual(rediscovered["clearedSuppressedCount"], 0)

    def test_collector_returns_to_confirmed_top_before_reading(self):
        collector = object.__new__(cleanup.MobileExchangeCollector)
        collector.max_pages = 4
        collector.adb = Path("adb")
        collector.device = "device"
        bottom = {"nodes": [], "entries": [dict(self.exchange, company="末页公司", job_title="末页岗位", job_id="") ]}
        top = {"nodes": [], "entries": [self.exchange]}
        captured = [top, top]
        collector.entries = lambda page: page["entries"]
        collector.capture = lambda label: captured.pop(0)
        with patch.object(cleanup, "resource_node", return_value={"bounds": "[0,0][1080,2000]"}), \
             patch.object(cleanup, "bounds", return_value=(0, 0, 1080, 2000)), \
             patch.object(cleanup, "run_adb") as adb, patch.object(cleanup.time, "sleep"):
            result = collector.return_to_top(bottom)
        self.assertEqual(result, top)
        self.assertEqual(adb.call_count, 2)
        self.assertEqual(captured, [])

    def test_missing_or_naive_observation_time_never_resurrects_old_job(self):
        state = {"jobs": {"real-remove": {"clearedAt": "2026-12-13T14:17:00+08:00"}}}
        for value in (None, "2026-12-14 04:00:00"):
            with self.subTest(value=value):
                job = dict(self.remove, mobile_captured_at=value)
                if value is not None:
                    with self.assertRaises(ValueError):
                        cleanup.filter_previously_cleared([job], state)
                else:
                    allowed, suppressed = cleanup.filter_previously_cleared([job], state)
                    self.assertEqual(allowed, [])
                    self.assertEqual(suppressed, ["real-remove"])


if __name__ == "__main__":
    unittest.main()
