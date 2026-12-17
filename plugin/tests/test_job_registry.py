import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "job_registry.py"
SPEC = importlib.util.spec_from_file_location("job_registry", MODULE_PATH)
job_registry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(job_registry)


class JobRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        self.data = self.workspace / "boss-career-data"
        self.data.mkdir()
        self.jobs_path = self.data / "jobs.json"

    def tearDown(self):
        self.temp.cleanup()

    def write_jobs(self, jobs):
        self.jobs_path.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")

    def test_numbers_are_stable_across_reordering_and_absence(self):
        first = [{"job_id": "job-b", "title": "岗位 B"}, {"job_id": "job-a", "title": "岗位 A"}]
        self.write_jobs(first)
        mapping = job_registry.register_jobs(self.workspace, first)
        self.assertEqual(mapping, {"job-b": "J000001", "job-a": "J000002"})
        job_registry.register_jobs(self.workspace, [{"job_id": "job-a", "title": "岗位 A 新标题"}])
        self.assertEqual(job_registry.resolve_job_reference(self.workspace, "J000001"), ("job-b", "J000001"))
        self.assertEqual(job_registry.resolve_job_reference(self.workspace, "job-a"), ("job-a", "J000002"))

    def test_new_job_gets_next_number_without_reusing_missing_number(self):
        job_registry.register_jobs(self.workspace, [{"job_id": "job-a"}, {"job_id": "job-b"}])
        job_registry.register_jobs(self.workspace, [{"job_id": "job-b"}, {"job_id": "job-c"}])
        self.assertEqual(job_registry.resolve_job_reference(self.workspace, "job-c")[1], "J000003")
        registry = json.loads((self.data / "job-registry.json").read_text(encoding="utf-8"))
        self.assertEqual(set(registry["jobs"]), {"job-a", "job-b", "job-c"})

    def test_existing_jobs_receive_numbers_in_jobs_file(self):
        jobs = [{"job_id": "job-a", "title": "岗位 A"}]
        self.write_jobs(jobs)
        job_registry.register_jobs(self.workspace, jobs)
        stored = json.loads(self.jobs_path.read_text(encoding="utf-8"))
        self.assertEqual(stored[0]["job_number"], "J000001")

    def test_unknown_or_duplicate_number_fails_closed(self):
        job_registry.register_jobs(self.workspace, [{"job_id": "job-a"}])
        with self.assertRaises(ValueError):
            job_registry.resolve_job_reference(self.workspace, "J999999")
        path = self.data / "job-registry.json"
        registry = json.loads(path.read_text(encoding="utf-8"))
        registry["jobs"]["job-b"] = dict(registry["jobs"]["job-a"])
        path.write_text(json.dumps(registry), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            job_registry.load_registry(self.workspace)


if __name__ == "__main__":
    unittest.main()
