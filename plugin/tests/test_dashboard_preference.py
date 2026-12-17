#!/usr/bin/env python3
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "boss-career-automation" / "automation.py"
SPEC = importlib.util.spec_from_file_location("boss_dashboard_automation", MODULE_PATH)
automation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(automation)


class DashboardPreferenceRemovalTest(unittest.TestCase):
    def run_removal(self, entry, payload):
        with tempfile.TemporaryDirectory(prefix="preference-remove-", dir=ROOT / "boss-career-data" / "resume-build") as temporary:
            workspace = Path(temporary)
            data = workspace / "boss-career-data"
            helper = workspace / "plugin" / "skills" / "boss-career-assistant" / "scripts"
            data.mkdir(parents=True)
            helper.mkdir(parents=True)
            (helper / "assistant_data.py").write_text("", encoding="utf-8")
            (helper / "recommendation_archive.py").write_text("", encoding="utf-8")
            profile = {
                "target_roles": ["关卡策划"],
                "preferred_job_pool": [entry],
                "auto_favorite": {"minimum_score": 60},
            }
            (data / "profile.json").write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
            (data / "jobs.json").write_text(json.dumps([{
                "job_id": "example-job-001",
                "title": "关卡策划实习生",
                "company": "示例游戏",
                "channel": "mobile_app",
            }], ensure_ascii=False), encoding="utf-8")
            (data / "recommendations.json").write_text("[]", encoding="utf-8")
            (data / "discovery-plan.json").write_text("{}", encoding="utf-8")
            original_helper = automation.run_helper
            automation.run_helper = lambda *args: None
            try:
                result = automation.run({"input": {
                    "operation": "remove_preference",
                    "workspacePath": str(workspace),
                    **payload,
                }})
            finally:
                automation.run_helper = original_helper
            saved = json.loads((data / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["preferred_job_pool"], [])
            self.assertEqual(result["artifact"]["preferencePool"], [])
            self.assertEqual(result["artifact"]["preferenceAction"]["status"], "removed")
            self.assertIn("已移出偏好池", result["artifact"]["summary"])

    def test_remove_manual_entry_by_job_id(self):
        entry = {
            "job_id": "example-job-001",
            "company": "示例游戏",
            "job_title": "关卡策划实习生",
        }
        self.run_removal(entry, {"job_id": entry["job_id"], "company": entry["company"], "job_title": entry["job_title"]})

    def test_remove_legacy_entry_by_company_and_title(self):
        entry = {"company": "示例科技", "job_title": "技术美术", "interaction_type": "有交换"}
        self.run_removal(entry, {"job_id": "", "company": entry["company"], "job_title": entry["job_title"]})

    def test_current_settings_expose_balanced_scoring_for_display(self):
        profile = {
            "auto_favorite": {"minimum_score": 60},
            "snapshot_retention_days": 14,
            "scoring_weights": {"role": 15, "skills": 25, "keywords": 5, "location": 5, "responsibilities": 25, "domain": 15, "experience": 10},
            "related_role_scoring": {"max_bonus": 6, "source_job_exact": 6, "related_role_exact": 4, "related_role_synonym": 2},
            "large_company_scoring": {"bonus": 3, "max_bonus": 3},
            "gap_scoring": {"max_penalty": 20, "severity_weights": {"critical": 8, "major": 4, "minor": 1, "unconfirmed": 2}},
        }
        settings = automation.current_settings(profile)
        self.assertEqual(settings["scoring_weights"]["skills"], 25)
        self.assertEqual(settings["related_role_scoring"]["max_bonus"], 6)
        self.assertEqual(settings["large_company_scoring"]["max_bonus"], 3)
        self.assertEqual(settings["gap_scoring"]["severity_weights"]["major"], 4)
        self.assertEqual(settings["snapshot_retention_days"], 14)
        self.assertEqual(automation.current_settings({})["snapshot_retention_days"], 7)

    def test_widget_displays_weights_and_raw_score_labels(self):
        html = (ROOT / "boss-career-ui" / "widget.html").read_text(encoding="utf-8")
        self.assertIn("renderWeightPolicy(settings)", html)
        self.assertIn("规则原始分", html)
        self.assertIn("语义原始分", html)
        self.assertIn("weighted_score_components", html)
        self.assertIn("job.job_number", html)
        self.assertIn("页面只展示评分脚本结果，不重新计算总分", html)
        self.assertIn('name="snapshot_retention_days"', html)
        self.assertIn("snapshot_retention_days: retentionDays", html)
        self.assertIn("每日任务末尾清理", html)
        self.assertIn("renderFeatureOverview()", html)
        for label in ("双通道岗位发现", "完整 JD 与语义评估", "可解释评分与缺口", "定向简历生成", "偏好池与求职推进", "每日任务与数据治理"):
            self.assertIn(label, html)

    def test_cross_harness_frontend_guide_is_generic_and_actionable(self):
        guide = (ROOT / "plugin" / "skills" / "boss-career-assistant" / "references" / "dashboard-frontend-guide.md").read_text(encoding="utf-8")
        for harness in ("Deepseek Harness", "Workbuddy", "Codex", "Claude Code"):
            self.assertIn(harness, guide)
        self.assertIn("可直接复用的通用 Harness 提示词", guide)
        self.assertIn("{{HOST_CAPABILITIES}}", guide)
        self.assertIn("不使用模拟岗位冒充真实结果", guide)
        self.assertIn("无法写操作时明确降级为只读", guide)
        self.assertNotIn("Agent" + "Tools", guide)
        self.assertNotIn("C:\\\\" + "Users", guide)


if __name__ == "__main__":
    unittest.main()
