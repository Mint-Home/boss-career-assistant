#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("mobile_outreach", SCRIPTS / "mobile_outreach.py")
mobile = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(mobile)


class CitySelectionTests(unittest.TestCase):
    def test_unlisted_current_city_does_not_select_skill_unlimited_tag(self):
        session = mobile.OutreachSession.__new__(mobile.OutreachSession)
        session.flow = type("FakeFlow", (), {"capture": lambda self, label: page})()
        page = {"nodes": [
            {"resourceId": "com.hpbr.bosszhipin:id/tv_tab_label", "text": "职位", "bounds": "[60,240][216,377]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_tab_label", "text": "AI问闪闪", "bounds": "[372,240][528,377]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_tab_label", "text": "成都", "bounds": "[30,404][192,487]"},
            {"resourceId": "com.hpbr.bosszhipin:id/tv_label", "text": "不限", "bounds": "[60,542][210,625]"},
        ]}
        self.assertIs(session.switch_city(page, "成都"), page)


if __name__ == "__main__":
    unittest.main()
