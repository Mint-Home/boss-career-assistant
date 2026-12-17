#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1] / "scripts/outreach_coverage.py"
spec = importlib.util.spec_from_file_location("outreach_coverage", MODULE)
coverage = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(coverage)


def save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class OutreachCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "boss-career-data"
        self.data.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_candidate_scope_includes_missing_resume_and_excludes_ineligible(self):
        save(self.data / "profile.json", {"outreach": {"minimum_score": 60}, "recommendation_exclusions": {"excluded": {}}})
        save(self.data / "recommendations.json", [
            {"job_id": "sent", "channel": "mobile_app", "eligible": True, "recommended": True, "semantic_status": "complete", "score": 90},
            {"job_id": "needs_resume", "channel": "mobile_app", "eligible": True, "recommended": True, "semantic_status": "complete", "score": 80},
            {"job_id": "excluded", "channel": "mobile_app", "eligible": True, "recommended": True, "semantic_status": "complete", "score": 85},
            {"job_id": "below", "channel": "mobile_app", "eligible": True, "recommended": True, "semantic_status": "complete", "score": 59},
            {"job_id": "not_recommended", "channel": "mobile_app", "eligible": True, "recommended": False, "semantic_status": "complete", "score": 95},
        ])
        save(self.data / "outreach-results.json", {"jobs": {"sent": {"pngSent": True, "greetingSent": True, "pdfSent": True}}})
        items, threshold = coverage.build_candidates(self.root)
        self.assertEqual(threshold, 60)
        self.assertEqual([(item["job_id"], item["coverageStatus"]) for item in items],
                         [("sent", "already_sent"), ("needs_resume", "pending")])

    def test_existing_lock_prevents_clobbering_active_ledger(self):
        save(self.data / "profile.json", {"outreach": {"minimum_score": 60}})
        save(self.data / "recommendations.json", [])
        save(self.data / "outreach-results.json", {"jobs": {}})
        ledger = self.data / "coverage.json"
        ledger.write_text("active-ledger-must-survive", encoding="utf-8")
        ledger.with_suffix(".lock").write_text("other-process", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "已在运行或遗留锁文件"):
            coverage.precheck(self.root, ledger, None, 12)
        self.assertEqual(ledger.read_text(encoding="utf-8"), "active-ledger-must-survive")

    def test_filter_only_allows_live_uncontacted_jobs(self):
        ledger = self.data / "coverage.json"
        save(ledger, {"scanFinished": True, "reconciled": True, "items": [
            {"job_id": "a", "coverageStatus": "uncontacted"},
            {"job_id": "b", "coverageStatus": "contacted_skip"},
            {"job_id": "c", "coverageStatus": "verify_failed"},
        ]})
        source = self.data / "source.json"
        save(source, [{"job": {"job_id": key}} for key in ("a", "b", "c", "d")])
        output = self.data / "filtered.json"
        report = coverage.filter_resume_input(self.root, ledger, source, output)
        self.assertEqual(report["sourceCount"], 4)
        self.assertEqual(report["selectedCount"], 1)
        self.assertEqual([item["job"]["job_id"] for item in json.loads(output.read_text(encoding="utf-8"))], ["a"])
        self.assertEqual({item["job_id"] for item in report["omitted"]}, {"b", "c", "d"})

    def test_audit_reconciles_every_status_and_requires_all_gates(self):
        statuses = ["already_sent", "contacted_skip", "uncontacted", "uncontacted", "unknown", "verify_failed", "uncontacted"]
        ids = ["sent", "contacted", "ready", "missing", "unknown", "failed", "partial"]
        ledger = self.data / "coverage.json"
        save(ledger, {"scanFinished": True, "reconciled": True, "items": [
            {"job_id": jid, "coverageStatus": status} for jid, status in zip(ids, statuses)
        ]})
        out = self.data / "ready"
        out.mkdir()
        paths = {kind: out / f"resume.{kind}" for kind in coverage.ARTIFACTS}
        for path in paths.values():
            path.write_text("evidence", encoding="utf-8")
        save(self.data / "resume-generation-manifest.mobile_app.json", {"generated": [{
            "job_id": "ready", **{key: str(value) for key, value in paths.items()},
            "validation": {"htmlStaticPassed": True, "docxGatePassed": True, "pdfInspectPassed": True, "visualReviewed": True},
        }]})
        save(self.data / "outreach-results.json", {"jobs": {
            "sent": {"pngSent": True, "greetingSent": True, "pdfSent": True},
            "partial": {"pngSent": True, "greetingSent": False, "pdfSent": False},
        }})
        report = coverage.audit(self.root, ledger, self.data / "audit.json")
        self.assertTrue(report["reconciled"])
        self.assertEqual(report["totalRecommended"], 7)
        self.assertEqual(sum(report["summary"].values()), 7)
        expected = {"sent": "preexisting_sent", "contacted": "contacted_skip", "ready": "ready_to_send",
                    "missing": "needs_resume", "unknown": "unknown", "failed": "verify_failed", "partial": "partial_success"}
        self.assertEqual({item["job_id"]: item["finalStatus"] for item in report["items"]}, expected)
        self.assertFalse(report["noUnreviewedReadyJobs"])


if __name__ == "__main__":
    unittest.main()
