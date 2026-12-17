from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import mobile_keyword_bridge


class MobileKeywordBridgeTests(unittest.TestCase):
    def test_html_escapes_query_and_script_delimiters(self):
        query = '游戏</script><script>alert("x")</script>'
        page = mobile_keyword_bridge.build_keyword_html(query)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("\\u003c/script>", page)
        self.assertNotIn('游戏</script><script>alert("x")</script>', page)

    def test_multiline_text_uses_textarea_without_losing_line_breaks(self):
        query = "第一行\n第二行"
        page = mobile_keyword_bridge.build_keyword_html(query)
        self.assertIn('<textarea id="keyword"', page)
        self.assertIn("第一行\n第二行</textarea>", page)
        self.assertIn('const expected = "第一行\\n第二行";', page)

    def test_tap_uses_accessibility_bounds(self):
        node = {"bounds": "[100,200][300,400]", "resourceId": "keyword"}
        with patch.object(mobile_keyword_bridge, "run_adb") as run:
            mobile_keyword_bridge.tap_node(Path("adb"), "device", node)
        run.assert_called_once_with(Path("adb"), "device", ["shell", "input", "tap", "200", "300"])

    def test_success_requires_exact_readback_and_never_submits(self):
        query = "Unity开发工程师"
        pages = [
            {"ok": True, "nodes": [{"resourceId": "keyword", "text": query, "bounds": "[0,0][100,100]"}]},
            {"ok": True, "nodes": [
                {"resourceId": mobile_keyword_bridge.SEARCH_INPUT, "text": "旧链接", "bounds": "[0,0][100,100]"},
                {"resourceId": mobile_keyword_bridge.CLEAR_BUTTON, "text": "", "bounds": "[100,0][200,100]"},
            ]},
            {"ok": True, "nodes": [{"resourceId": mobile_keyword_bridge.SEARCH_INPUT, "text": "", "bounds": "[0,0][100,100]"}]},
            {"ok": True, "nodes": [
                {"resourceId": mobile_keyword_bridge.SEARCH_INPUT, "text": query, "bounds": "[0,0][100,100]"},
                {"resourceId": mobile_keyword_bridge.CLEAR_BUTTON, "text": "", "bounds": "[100,0][200,100]"},
            ]},
        ]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(mobile_keyword_bridge, "mobile_status", return_value={"status": "connected", "selectedDevice": "device"}), \
                patch.object(mobile_keyword_bridge, "find_adb", return_value=Path("adb")), \
                patch.object(mobile_keyword_bridge, "ensure_config", return_value={}), \
                patch.object(mobile_keyword_bridge, "select_browser", return_value="com.huawei.browser"), \
                patch.object(mobile_keyword_bridge, "snapshot", side_effect=pages), \
                patch.object(mobile_keyword_bridge, "tap_node"), \
                patch.object(mobile_keyword_bridge, "run_adb") as run, \
                patch.object(mobile_keyword_bridge.time, "sleep"):
            result = mobile_keyword_bridge.copy_keyword_to_boss(Path(directory), query)
        self.assertTrue(result["verified"])
        self.assertFalse(result["searchSubmitted"])
        self.assertEqual(result["readBack"], query)
        self.assertFalse(any("tv_search" in argument for call in run.call_args_list for argument in call.args[2]))

    def test_mismatch_stops_before_search_submission(self):
        query = "游戏系统策划"
        pages = [
            {"ok": True, "nodes": [{"resourceId": "keyword", "text": query, "bounds": "[0,0][100,100]"}]},
            {"ok": True, "nodes": [{"resourceId": mobile_keyword_bridge.SEARCH_INPUT, "text": "", "bounds": "[0,0][100,100]"}]},
            {"ok": True, "nodes": [{"resourceId": mobile_keyword_bridge.SEARCH_INPUT, "text": "旧岗位链接", "bounds": "[0,0][100,100]"}]},
        ]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(mobile_keyword_bridge, "mobile_status", return_value={"status": "connected", "selectedDevice": "device"}), \
                patch.object(mobile_keyword_bridge, "find_adb", return_value=Path("adb")), \
                patch.object(mobile_keyword_bridge, "ensure_config", return_value={}), \
                patch.object(mobile_keyword_bridge, "select_browser", return_value="com.huawei.browser"), \
                patch.object(mobile_keyword_bridge, "snapshot", side_effect=pages), \
                patch.object(mobile_keyword_bridge, "tap_node"), \
                patch.object(mobile_keyword_bridge, "run_adb") as run, \
                patch.object(mobile_keyword_bridge.time, "sleep"):
            with self.assertRaises(mobile_keyword_bridge.KeywordBridgeError) as caught:
                mobile_keyword_bridge.copy_keyword_to_boss(Path(directory), query)
        self.assertEqual(caught.exception.code, "keyword_readback_mismatch")
        self.assertEqual(caught.exception.details["actual"], "旧岗位链接")
        self.assertFalse(any("tv_search" in argument for call in run.call_args_list for argument in call.args[2]))


if __name__ == "__main__":
    unittest.main()
