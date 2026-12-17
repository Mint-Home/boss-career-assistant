import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / "skills" / "boss-career-assistant" / "scripts" / "snapshot_maintenance.py"
SPEC = importlib.util.spec_from_file_location("snapshot_maintenance", SCRIPT)
maintenance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(maintenance)


class SnapshotMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        self.data = self.workspace / "boss-career-data"
        self.captures = self.data / "mobile-channel" / "captures"
        self.captures.mkdir(parents=True)
        (self.data / "profile.json").write_text(
            json.dumps({"snapshot_retention_days": 7}), encoding="utf-8"
        )
        self.now = datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.temporary.cleanup()

    def snapshot(self, name, age_days):
        path = self.captures / name
        path.mkdir()
        (path / "capture.json").write_text('{"ok":true}', encoding="utf-8")
        (path / "ui.xml").write_text("<hierarchy />", encoding="utf-8")
        timestamp = (self.now - timedelta(days=age_days)).timestamp()
        os.utime(path, (timestamp, timestamp))
        return path

    def test_preview_and_apply_keep_recent_failure_and_referenced_snapshots(self):
        old = self.snapshot("20261101-040000-full3-keyword-open-search", 20)
        recent = self.snapshot("20261129-040000-full3-keyword-open-search", 1)
        failed = self.snapshot("20261001-040000-full3-keyword-error", 30)
        referenced = self.snapshot("20260901-040000-full3-expected-detail", 60)
        (self.data / "mobile-channel" / "run-state.json").write_text(json.dumps({
            "lastCaptureFile": str(referenced / "capture.json"),
        }), encoding="utf-8")

        preview = maintenance.cleanup_snapshots(self.workspace, now=self.now)
        self.assertTrue(preview["dryRun"])
        self.assertEqual(preview["eligibleCount"], 1)
        self.assertEqual(preview["recentCount"], 1)
        self.assertEqual(preview["protectedCount"], 2)
        self.assertTrue(old.exists())
        self.assertEqual(preview["candidateSample"][0]["name"], old.name)

        result = maintenance.cleanup_snapshots(self.workspace, apply=True, now=self.now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["deletedCount"], 1)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(failed.exists())
        self.assertTrue(referenced.exists())
        report = json.loads((self.data / "snapshot-cleanup-report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["deletedCount"], 1)
        self.assertEqual(report["retentionDays"], 7)

    def test_profile_retention_and_cli_override_are_validated(self):
        old = self.snapshot("20261120-040000-full3-keyword-open-search", 5)
        result = maintenance.cleanup_snapshots(self.workspace, retention_days=3, now=self.now)
        self.assertEqual(result["eligibleCount"], 1)
        self.assertTrue(old.exists())
        for invalid in (0, 366, 1.5, True, "7"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    maintenance.cleanup_snapshots(self.workspace, retention_days=invalid, now=self.now)

    def test_checkpoint_reference_is_protected(self):
        referenced = self.snapshot("20260801-040000-full3-recommended-feed-detail", 90)
        checkpoint = self.data / "mobile-channel" / "full-discovery-checkpoint.json"
        checkpoint.write_text(json.dumps({
            "evidence": str(referenced / "ui.xml").replace("\\", "/"),
        }), encoding="utf-8")
        result = maintenance.cleanup_snapshots(self.workspace, now=self.now)
        self.assertEqual(result["eligibleCount"], 0)
        self.assertEqual(result["protectedCount"], 1)

    def test_unreadable_current_state_fails_closed(self):
        old = self.snapshot("20260101-040000-full3-keyword-open-search", 300)
        (self.data / "mobile-channel" / "run-state.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            maintenance.cleanup_snapshots(self.workspace, apply=True, now=self.now)
        self.assertTrue(old.exists())

    def test_unexpected_files_are_not_deleted(self):
        unexpected = self.captures / "notes.txt"
        unexpected.write_text("keep", encoding="utf-8")
        timestamp = (self.now - timedelta(days=100)).timestamp()
        os.utime(unexpected, (timestamp, timestamp))
        result = maintenance.cleanup_snapshots(self.workspace, apply=True, now=self.now)
        self.assertEqual(result["skippedCount"], 1)
        self.assertTrue(unexpected.exists())


if __name__ == "__main__":
    unittest.main()
