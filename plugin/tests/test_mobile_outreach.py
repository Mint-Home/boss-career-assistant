import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import mobile_outreach


class MobileOutreachTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = Path(self.temp.name) / "boss-career-data"
        self.data.mkdir()
        (self.data / "profile.json").write_text(json.dumps({"outreach": {"enabled": False}}), encoding="utf-8")
        (self.data / "outreach-queue.json").write_text(json.dumps({"persistentOutreachEnabled": False}), encoding="utf-8")
        self.session = mobile_outreach.OutreachSession.__new__(mobile_outreach.OutreachSession)
        self.session.data = self.data
        self.session.job_id = "real-job"
        self.session.job = {"title": "视觉设计师", "salary": "18-25K"}

    def tearDown(self):
        self.temp.cleanup()

    def test_write_authorization_binds_real_job_id_not_local_number(self):
        self.session.authorize(SimpleNamespace(authorize_send="real-job"))
        with self.assertRaisesRegex(RuntimeError, "真实 job_id"):
            self.session.authorize(SimpleNamespace(authorize_send="J000001"))

    def test_persistent_outreach_cannot_enable_writes(self):
        (self.data / "profile.json").write_text(json.dumps({"outreach": {"enabled": True}}), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "必须为 false"):
            self.session.authorize(SimpleNamespace(authorize_send="real-job"))

    def test_latest_non_intern_salary_policy_blocks_writes(self):
        self.session.job["salary"] = "5-8K"
        (self.data / "profile.json").write_text(json.dumps({
            "outreach": {"enabled": False},
            "salary_policy": {"non_intern_min_salary_k": 10},
        }), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "低于 10K 投递下限"):
            self.session.authorize(SimpleNamespace(authorize_send="real-job"))

    def test_chat_company_accepts_only_verified_alias_or_detail_identity(self):
        item = {"company": "公司主体"}
        status = {"company": "公司主体", "locator": {"listCompany": "品牌名"}}
        self.assertTrue(mobile_outreach.chat_company_matches("品牌名", item, status))
        self.assertTrue(mobile_outreach.chat_company_matches("公司主体", item, status))
        self.assertFalse(mobile_outreach.chat_company_matches("其他公司", item, status))

    def test_changsha_is_recognized_as_switchable_city(self):
        self.assertIn("长沙", mobile_outreach.CITIES)

    def write_chat_ui(self, input_bounds, emotion_bounds, send_bounds, duplicate_send=False):
        extra_send = f'<node resource-id="" class="android.widget.ImageView" clickable="true" enabled="true" bounds="{send_bounds}" />' if duplicate_send else ""
        xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<hierarchy>
  <node resource-id="com.hpbr.bosszhipin:id/editText_with_scrollbar" class="android.widget.EditText" bounds="{input_bounds}" />
  <node resource-id="com.hpbr.bosszhipin:id/mEmotionView" class="android.widget.ImageView" bounds="{emotion_bounds}" />
  <node resource-id="" class="android.widget.ImageView" clickable="true" enabled="true" bounds="{send_bounds}" />
  {extra_send}
</hierarchy>'''
        path = self.data / "ui.xml"
        path.write_text(xml, encoding="utf-8")
        return path

    def test_keyboard_send_button_uses_live_xml_center(self):
        input_node = {"bounds": "[147,1097][825,1446]"}
        path = self.write_chat_ui(input_node["bounds"], "[825,1362][909,1446]", "[948,1362][1032,1446]")
        self.assertEqual(mobile_outreach.greeting_send_point(input_node, path), (990, 1404))

    def test_no_keyboard_send_button_uses_live_xml_center(self):
        input_node = {"bounds": "[147,2160][825,2208]"}
        path = self.write_chat_ui(input_node["bounds"], "[825,2148][909,2232]", "[948,2148][1032,2232]")
        self.assertEqual(mobile_outreach.greeting_send_point(input_node, path), (990, 2190))

    def test_ambiguous_send_buttons_fail_closed(self):
        input_node = {"bounds": "[147,1097][825,1446]"}
        path = self.write_chat_ui(input_node["bounds"], "[825,1362][909,1446]", "[948,1362][1032,1446]", duplicate_send=True)
        with self.assertRaisesRegex(RuntimeError, "不唯一"):
            mobile_outreach.greeting_send_point(input_node, path)

    def test_read_status_is_stronger_delivery_evidence(self):
        self.session.job_number = "J000001"
        result = {"pngSent": True, "greetingSent": False, "greetingAttemptedAt": "before", "pdfSent": True, "evidence": {}}
        self.session.ready_item = lambda: {}
        self.session.result = lambda: result
        self.session.greeting_text = lambda item: "hello"
        self.session.capture_path = lambda: "capture.json"
        self.session.save_result = lambda: None
        self.session.status = lambda: {"job_id": "real-job", "status": "uncontacted"}
        saved_status = {}
        self.session.save_status = saved_status.update
        self.session.flow = SimpleNamespace(capture=lambda label: {"capturedAt": "now", "nodes": [
            {"text": "hello", "resourceId": "tv_text", "bounds": "[100,100][500,200]"},
            {"text": "已读", "resourceId": "com.hpbr.bosszhipin:id/mMsgTvStatus", "bounds": "[100,205][160,230]"},
            {"text": "介绍自己回复率更高哦~", "resourceId": "com.hpbr.bosszhipin:id/editText_with_scrollbar", "bounds": "[147,2210][825,2232]"},
        ]})
        checked = self.session.check_delivery(SimpleNamespace())
        self.assertTrue(checked["greetingSent"])
        self.assertFalse(checked["needsVisualRecheck"])
        self.assertEqual(saved_status["status"], "contacted")

    def test_pdf_request_pending_counts_as_submitted_without_waiting_for_recipient(self):
        self.session.job_number = "J000142"
        preview = self.data / "pdf-preview.png"
        preview.write_bytes(b"preview")
        result = {
            "pngSent": True, "greetingSent": True, "pdfSent": False,
            "pdfAttemptedAt": "before", "pdfUploaded": True,
            "evidence": {"pdfUpload": {"localPdf": "候选人_文学策划.pdf", "previewScreenshot": str(preview)}},
        }
        self.session.ready_item = lambda: (_ for _ in ()).throw(RuntimeError("already contacted"))
        self.session.pdf_item = lambda: {"pdf": "候选人_文学策划.pdf"}
        self.session.result = lambda: result
        self.session.capture_path = lambda: "capture.json"
        self.session.screenshot = lambda name: str(preview)
        self.session.save_result = lambda: None
        self.session.status = lambda: {"job_id": "real-job", "status": "contacted"}
        self.session.save_status = lambda status: None
        self.session.flow = SimpleNamespace(capture=lambda label: {"capturedAt": "now", "nodes": [
            {"text": "请求中", "resourceId": "com.hpbr.bosszhipin:id/mTextView", "bounds": "[621,372][729,421]"},
        ]})
        checked = self.session.check_delivery(SimpleNamespace())
        self.assertTrue(checked["pdfSent"])
        self.assertTrue(checked["pdfRequestPendingConfirmation"])
        self.assertTrue(checked["complete"])
        self.assertEqual(result["evidence"]["pdfDelivery"]["completionBasis"], "request_submitted_waiting_recipient_confirmation")

    def test_pdf_response_to_recipient_request_accepts_new_status_icon(self):
        self.session.job_number = "J000528"
        preview = self.data / "pdf-preview.png"
        preview.write_bytes(b"preview")
        result = {
            "pngSent": False, "greetingSent": False, "pdfSent": False,
            "pdfAttemptedAt": "before", "pdfUploaded": True,
            "evidence": {"pdfUpload": {"localPdf": "候选人_3D资产.pdf", "previewScreenshot": str(preview)}},
        }
        self.session.ready_item = lambda: (_ for _ in ()).throw(RuntimeError("pdf only"))
        self.session.pdf_item = lambda: {"pdf": "候选人_3D资产.pdf"}
        self.session.result = lambda: result
        self.session.capture_path = lambda: "capture.json"
        self.session.screenshot = lambda name: str(preview)
        self.session.save_result = lambda: None
        self.session.status = lambda: {"job_id": "real-job", "status": "contacted", "identityVerified": True}
        self.session.save_status = lambda status: None
        self.session.flow = SimpleNamespace(capture=lambda label: {"capturedAt": "now", "nodes": [
            {"text": "发简历", "resourceId": "com.hpbr.bosszhipin:id/mTextView", "bounds": "[621,372][729,421]"},
            {"text": "", "resourceId": "com.hpbr.bosszhipin:id/mStatusView", "bounds": "[687,282][723,318]"},
        ]})
        checked = self.session.check_delivery(SimpleNamespace())
        self.assertTrue(checked["pdfSent"])
        self.assertFalse(checked["pdfRequestPendingConfirmation"])
        self.assertTrue(checked["complete"])
        self.assertEqual(result["evidence"]["pdfDelivery"]["completionBasis"], "recipient_request_response_status")


if __name__ == "__main__":
    unittest.main()
