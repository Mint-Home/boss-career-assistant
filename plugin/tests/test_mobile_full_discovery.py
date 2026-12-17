import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import assistant_data
import mobile_full_discovery as discovery


class MobileFullDiscoveryTests(unittest.TestCase):
    def test_plan_uses_latest_profile_and_only_confirmed_expected_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            profile = assistant_data.load_json(root / "profile.json")
            profile["target_roles"] = ["新 Unity 方向", "游戏系统策划"]
            profile["preferred_job_pool"] = [{"job_title": "不得进入搜索"}]
            assistant_data.save_json(root / "profile.json", profile)
            sources = discovery.planned_sources(workspace, ["实际期望 A", "实际期望 B"])
            self.assertEqual(sources, [
                "recommended_feed", "expected:实际期望 A", "expected:实际期望 B",
                "keyword:新 Unity 方向", "keyword:游戏系统策划",
            ])
            self.assertNotIn("keyword:不得进入搜索", sources)
            config = assistant_data.load_json(root / "mobile-channel.json")
            self.assertEqual(config["expectedJobTabs"], ["实际期望 A", "实际期望 B"])

    def test_plan_rejects_unverified_expected_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            with self.assertRaisesRegex(ValueError, "不得从 Profile 猜测"):
                discovery.planned_sources(workspace)

    def test_entries_keep_partial_bottom_item_without_inventing_company(self):
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        page = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_position_name", "text": "第一岗位", "bounds": "[72,100][700,180]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_company_name", "text": "第一公司", "bounds": "[72,200][300,250]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_position_name", "text": "底部岗位 &@", "bounds": "[72,2057][811,2190]"},
        ]}
        entries = flow.entries(page)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["listTitle"], "底部岗位")
        self.assertEqual(entries[1]["listCompany"], "")

    def test_long_jd_scrolls_and_taps_end_until_fully_expanded(self):
        collapsed = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_job_name", "text": "长 JD 岗位", "bounds": "[60,255][800,367]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "这是足够长的岗位描述，但当前仍然处于折叠状态……  查看更多", "bounds": "[60,948][1020,2139]"},
        ]}
        scrolled = {"nodes": [dict(collapsed["nodes"][1])]}
        full = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "这是足够长的岗位描述，现在已经完成展开，并包含全部职责、任职要求和补充说明。", "bounds": "[60,948][1020,2139]"},
        ]}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        flow.capture = MagicMock(side_effect=[collapsed, collapsed, scrolled, full])
        with patch.object(discovery, "run_adb") as run, patch.object(discovery.time, "sleep"):
            _, result = flow.expand_detail()
        self.assertNotIn("查看更多", discovery.field(result["nodes"], "tv_description"))
        commands = [call.args[2] for call in run.call_args_list]
        taps = [command for command in commands if "tap" in command]
        self.assertTrue(taps)
        self.assertTrue(all(command[3] == "915" for command in taps))
        self.assertTrue(any("swipe" in command for command in commands))

    def test_unexpanded_jd_is_rejected(self):
        collapsed = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_job_name", "text": "岗位", "bounds": "[60,255][800,367]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "仍然是折叠的岗位描述……  查看更多", "bounds": "[60,948][1020,2139]"},
        ]}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        flow.capture = MagicMock(return_value=collapsed)
        with patch.object(discovery, "run_adb"), patch.object(discovery.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "JD 未确认完整展开"):
                flow.expand_detail()

    def test_company_is_read_below_full_jd(self):
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        full = {"nodes": [{"resourceId": "com.hpbr.bosszhipin:id/rv_list", "bounds": "[0,0][1080,2139]"}]}
        company_page = {"nodes": [{"resourceId": "com.hpbr.bosszhipin:id/tv_com_name", "text": "详情下方真实公司"}]}
        flow.capture = MagicMock(return_value=company_page)
        with patch.object(discovery, "run_adb"), patch.object(discovery.time, "sleep"):
            company, _ = flow.scroll_for_company(full)
        self.assertEqual(company, "详情下方真实公司")

    def test_failed_round_retry_replaces_only_that_round(self):
        source = {
            "records": [{"round": 1, "job_id": "old-1"}, {"round": 1, "job_id": "old-2"}, {"round": 2, "job_id": "keep"}],
            "failures": [{"round": 1, "error": "old"}, {"round": 2, "error": "keep"}],
        }
        discovery.reset_round_history(source, 1)
        self.assertEqual(source["records"], [{"round": 2, "job_id": "keep"}])
        self.assertEqual(source["failures"], [{"round": 2, "error": "keep"}])

    def test_short_bottom_jd_scrolls_up_before_tapping(self):
        collapsed = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_job_name", "text": "底部长 JD", "bounds": "[60,255][800,700]"},
            {"resourceId": "com.hpbr.bosszhipin:id/rv_list", "bounds": "[0,0][1080,2132]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "折叠描述内容已经足够长……  查看更多", "bounds": "[60,1915][1020,2132]"},
        ]}
        scrolled = {"nodes": [
            dict(collapsed["nodes"][1]),
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "折叠描述内容已经足够长……  查看更多", "bounds": "[60,700][1020,1500]"},
        ]}
        full = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_description", "text": "完整描述内容已经足够长，所有职责、任职要求、项目协作方式和补充说明均已完整展开。", "bounds": "[60,700][1020,1500]"},
        ]}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        flow.capture = MagicMock(side_effect=[collapsed, scrolled, full])
        with patch.object(discovery, "run_adb") as run, patch.object(discovery.time, "sleep"):
            _, result = flow.expand_detail()
        swipes = [call.args[2] for call in run.call_args_list if "swipe" in call.args[2]]
        self.assertEqual(len(swipes), 1)
        self.assertGreater(int(swipes[0][4]), int(swipes[0][6]))
        self.assertNotIn("查看更多", discovery.field(result["nodes"], "tv_description"))

    def test_refresh_uses_search_result_list_not_filter_bar(self):
        page = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/recyclerview_filter_new", "bounds": "[0,378][1080,513]"},
            {"resourceId": "com.hpbr.bosszhipin:id/recyclerView_list", "bounds": "[0,654][1080,2232]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_position_name", "text": "搜索岗位", "bounds": "[72,726][636,799]"},
        ]}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        flow.capture = MagicMock(side_effect=[page, page])
        flow.recover_list = MagicMock()
        with patch.object(discovery, "run_adb") as run, patch.object(discovery.time, "sleep"):
            flow.refresh()
        swipe = next(call.args[2] for call in run.call_args_list if "swipe" in call.args[2])
        self.assertEqual(swipe[4], "794")
        flow.recover_list.assert_not_called()

    def test_open_search_reuses_existing_result_search_box(self):
        result_page = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/constraintLayout_search_input", "bounds": "[153,123][972,225]"},
        ]}
        search_page = {"nodes": [{"resourceId": "com.hpbr.bosszhipin:id/et_search", "bounds": "[153,123][972,225]"}]}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.adb = Path("adb")
        flow.device = "device"
        flow.launch_boss = MagicMock()
        flow.capture = MagicMock(side_effect=[result_page, search_page])
        with patch.object(discovery, "tap_node") as tap, patch.object(discovery.time, "sleep"):
            result = flow.open_search()
        self.assertIs(result, search_page)
        tap.assert_called_once()

    def test_expected_tab_leaves_search_results_before_finding_tabs(self):
        search_list = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/constraintLayout_search_input", "bounds": "[153,123][972,225]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_position_name", "text": "搜索岗位", "bounds": "[72,726][636,799]"},
        ]}
        recommendation_list = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/scroll_view", "bounds": "[0,100][1080,240]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_position_name", "text": "推荐岗位", "bounds": "[72,726][636,799]"},
        ]}
        selected = {"nodes": []}
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.launch_boss = MagicMock()
        flow.back = MagicMock()
        flow.capture = MagicMock(side_effect=[search_list, recommendation_list])
        flow.select_tab = MagicMock(return_value=selected)
        result = flow.ensure_list("视觉/交互设计")
        self.assertIs(result, selected)
        flow.back.assert_called_once()
        flow.select_tab.assert_called_once_with("视觉/交互设计", recommendation_list)

    def test_repeat_analysis_stops_only_when_full_page_is_known(self):
        source = {
            "rounds": {"2": {"status": "completed"}},
            "records": [
                {"round": 1, "job_id": "a"}, {"round": 1, "job_id": "b"},
                {"round": 2, "job_id": "b"}, {"round": 2, "job_id": "a"},
            ],
        }
        result = discovery.analyze_repeat_round(source, 2)
        self.assertTrue(result["allJobsRepeated"])
        self.assertEqual(result["newJobCount"], 0)
        self.assertEqual(result["duplicateJobCount"], 2)

    def test_repeat_analysis_continues_when_any_job_is_new(self):
        source = {
            "rounds": {"2": {"status": "completed"}},
            "records": [
                {"round": 1, "job_id": "a"},
                {"round": 2, "job_id": "a"}, {"round": 2, "job_id": "new"},
            ],
        }
        result = discovery.analyze_repeat_round(source, 2)
        self.assertFalse(result["allJobsRepeated"])
        self.assertEqual(result["newJobIds"], ["new"])

    def test_failed_or_empty_round_cannot_trigger_repeat_stop(self):
        failed = {"rounds": {"2": {"status": "failed"}}, "records": [{"round": 1, "job_id": "a"}, {"round": 2, "job_id": "a"}]}
        empty = {"rounds": {"2": {"status": "completed"}}, "records": [{"round": 1, "job_id": "a"}]}
        self.assertFalse(discovery.analyze_repeat_round(failed, 2)["allJobsRepeated"])
        self.assertFalse(discovery.analyze_repeat_round(empty, 2)["allJobsRepeated"])

    def test_adaptive_checkpoint_migrates_without_losing_sources(self):
        checkpoint = {"rounds": 3, "sources": {"recommended_feed": {"records": [{"job_id": "a"}]}}}
        discovery.configure_checkpoint(checkpoint, 12, True)
        self.assertEqual(checkpoint["rounds"], 12)
        self.assertEqual(checkpoint["stopMode"], "repeat_page")
        self.assertEqual(checkpoint["sources"]["recommended_feed"]["records"], [{"job_id": "a"}])
        with self.assertRaisesRegex(RuntimeError, "断点刷新轮数"):
            discovery.configure_checkpoint({"rounds": 3}, 4, False)

    def test_run_source_stops_after_second_fully_repeated_page(self):
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.workspace = Path("workspace")
        flow.until_repeat = True
        flow.rounds = 5
        flow.checkpoint = {"sources": {}}
        flow.save = MagicMock()
        flow.start_keyword = MagicMock(return_value={"page": 1})
        flow.refresh = MagicMock(return_value={"page": 2})
        entries = [
            {"visibleIndex": 1, "listTitle": "甲", "listCompany": "公司"},
            {"visibleIndex": 2, "listTitle": "乙", "listCompany": "公司"},
        ]
        flow.entries = MagicMock(side_effect=[entries, entries])
        flow.process_entry = MagicMock(side_effect=[
            {"job_id": "a", "description": "完整岗位描述"},
            {"job_id": "b", "description": "完整岗位描述"},
            {"job_id": "a", "description": "完整岗位描述"},
            {"job_id": "b", "description": "完整岗位描述"},
        ])
        with patch.object(discovery, "update_source"):
            result = flow.run_source("keyword:测试")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["stopReason"], "all_visible_jobs_repeated")
        self.assertEqual(result["stopRound"], 2)
        self.assertEqual(flow.process_entry.call_count, 4)

    def test_run_source_marks_safety_cap_as_blocked(self):
        flow = discovery.MobileFlow.__new__(discovery.MobileFlow)
        flow.workspace = Path("workspace")
        flow.until_repeat = True
        flow.rounds = 1
        flow.checkpoint = {"sources": {}}
        flow.save = MagicMock()
        flow.start_keyword = MagicMock(return_value={"page": 1})
        flow.entries = MagicMock(return_value=[{"visibleIndex": 1, "listTitle": "甲", "listCompany": "公司"}])
        flow.process_entry = MagicMock(return_value={"job_id": "a", "description": "完整岗位描述"})
        with patch.object(discovery, "update_source"):
            result = flow.run_source("keyword:测试")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stopReason"], "max_rounds_reached")


if __name__ == "__main__":
    unittest.main()
