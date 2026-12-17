import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "outreach_state.py"
SPEC = importlib.util.spec_from_file_location("outreach_state", MODULE_PATH)
outreach_state = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(outreach_state)


class OutreachStateTests(unittest.TestCase):
    def test_verified_query_is_reused_before_title_and_job_number_is_not_searchable(self):
        job = {"job_id": "real-id", "job_number": "J000042", "title": "视觉实现工程师(A30768)", "company": "公司主体", "location": "北京·顺义区"}
        locator = {"successfulSearches": [{"query": "视觉实现工程师", "city": "北京", "listCompany": "品牌名", "lastSucceededAt": "2026-11-30T20:00:00+08:00"}]}
        candidates = outreach_state.query_candidates(job, locator)
        self.assertEqual(candidates[0], {"query": "视觉实现工程师", "city": "北京", "listCompany": "品牌名"})
        self.assertTrue(all(item["query"] != "J000042" for item in candidates))
        self.assertTrue(any(item["query"] == "视觉实现工程师(A30768)" for item in candidates))

    def test_company_alias_is_explicit_and_truncation_is_supported(self):
        self.assertTrue(outreach_state.company_matches("理想汽车", "理想汽车"))
        self.assertTrue(outreach_state.company_matches("杭州深度求索人工.....", "杭州深度求索人工智能"))
        self.assertFalse(outreach_state.company_matches("理想汽车", "北京罗克维尔斯科技有限公司"))

    def test_success_history_is_deduplicated_and_latest_first(self):
        first = outreach_state.merge_search_success({}, {"query": "职称", "city": "北京", "listCompany": "品牌"})
        second = outreach_state.merge_search_success(first, {"query": "职称", "city": "北京", "listCompany": "品牌", "canonicalUrl": "https://example/job/real-id"})
        self.assertEqual(len(second["successfulSearches"]), 1)
        self.assertEqual(second["canonicalUrl"], "https://example/job/real-id")

    def test_unverified_attempt_blocks_blind_retry(self):
        result = {}
        outreach_state.mark_send_attempt(result, "png")
        with self.assertRaisesRegex(RuntimeError, "check-delivery"):
            outreach_state.assert_new_send_attempt(result, "png")
        result["pngSent"] = True
        with self.assertRaisesRegex(RuntimeError, "禁止重复发送"):
            outreach_state.assert_new_send_attempt(result, "png")

    def test_media_approval_requires_three_screenshots(self):
        result = {"mediaApproval": {"approved": True, "albumScreenshot": "a", "previewScreenshot": "b"}}
        self.assertFalse(outreach_state.media_approval_ready(result))
        result["mediaApproval"]["originalScreenshot"] = "c"
        self.assertTrue(outreach_state.media_approval_ready(result))

    def test_pdf_attempt_has_the_same_fail_closed_protection(self):
        result = {}
        outreach_state.mark_send_attempt(result, "pdf")
        with self.assertRaisesRegex(RuntimeError, "check-delivery"):
            outreach_state.assert_new_send_attempt(result, "pdf")
        result["pdfSent"] = True
        with self.assertRaisesRegex(RuntimeError, "禁止重复发送"):
            outreach_state.assert_new_send_attempt(result, "pdf")

    def test_new_outreach_requires_png_greeting_and_pdf(self):
        self.assertEqual(outreach_state.required_send_sides({}), ("png", "greeting", "pdf"))
        self.assertFalse(outreach_state.send_sides_complete({"pngSent": True, "greetingSent": True}, {}))
        self.assertTrue(outreach_state.send_sides_complete({"pngSent": True, "greetingSent": True, "pdfSent": True}, {}))

    def test_attachment_rotation_uses_current_name_and_sequential_slot(self):
        attachments = [
            {"name": "newest.pdf", "updatedAt": "2026.12.09 20:34"},
            {"name": "master.pdf", "updatedAt": "2026.10.13 14:53"},
            {"name": "old.pdf", "updatedAt": "2026.09.03 18:09"},
        ]
        plan = outreach_state.plan_pdf_attachment_rotation(attachments, "target.pdf", next_slot=2)
        self.assertEqual(plan["deleteName"], "master.pdf")
        self.assertEqual(plan["slot"], 2)
        self.assertEqual(plan["nextSlot"], 3)
        self.assertTrue(plan["requiresFreshNameVerification"])
        existing = outreach_state.plan_pdf_attachment_rotation(attachments, "master.pdf", next_slot=2)
        self.assertEqual(existing["action"], "use_existing")
        self.assertIsNone(existing["deleteName"])


if __name__ == "__main__":
    unittest.main()
