import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import boss_mobile


class BossMobileWindowsTests(unittest.TestCase):
    def test_adb_output_is_decoded_as_utf8_without_locale_crash(self):
        completed = subprocess.CompletedProcess(["adb"], 0, stdout="中文\ufffd".encode("utf-8"), stderr=b"")
        with patch.object(boss_mobile.subprocess, "run", return_value=completed) as run:
            output = boss_mobile.run_adb(Path("adb"), "device", ["devices"])
        self.assertIn("中文", output)
        self.assertNotIn("text", run.call_args.kwargs)

    def test_capture_path_is_ascii_even_for_chinese_source(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)

            def fake_adb(adb, device, arguments, timeout=8):
                if arguments[0] == "pull":
                    Path(arguments[2]).write_text("<hierarchy />", encoding="utf-8")
                return ""

            with patch.object(boss_mobile, "mobile_status", return_value={"status": "connected", "selectedDevice": "device"}), \
                    patch.object(boss_mobile, "find_adb", return_value=Path("adb")), \
                    patch.object(boss_mobile, "run_adb", side_effect=fake_adb):
                result = boss_mobile.capture_ui(workspace, None, None, "full3-keyword-游戏系统策划-0001-ensure-list")
            capture_path = Path(result["capturedAt"] and boss_mobile.ensure_config(workspace)["lastCaptureFile"])
            self.assertTrue(capture_path.is_file())
            self.assertTrue(re.fullmatch(r"[0-9A-Za-z_.\\:/-]+", str(capture_path)))
            payload = json.loads(capture_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["channel"], "mobile_app")


if __name__ == "__main__":
    unittest.main()
