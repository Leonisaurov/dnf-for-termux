from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "package_apt_source_tranches", ROOT / "scripts/package-apt-source-tranches.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class SelectJobsTests(unittest.TestCase):
    def setUp(self):
        self.schedule = {"jobs": [
            {"id": f"job-{number:04d}", "batch_ids": [f"batch-{number}"]}
            for number in range(1, 7)
        ]}

    def test_default_keeps_existing_first_three_behavior(self):
        self.assertEqual([row["id"] for row in MODULE.select_jobs(self.schedule)],
                         ["job-0001", "job-0002", "job-0003"])

    def test_exact_next_jobs_are_selected_from_scheduler(self):
        self.assertEqual([row["id"] for row in MODULE.select_jobs(
            self.schedule, ["job-0004", "job-0005", "job-0006"])],
            ["job-0004", "job-0005", "job-0006"])

    def test_rejects_out_of_order_selection(self):
        with self.assertRaisesRegex(MODULE.TrancheError, "scheduler order"):
            MODULE.select_jobs(self.schedule, ["job-0005", "job-0004"])

    def test_rejects_unknown_job(self):
        with self.assertRaisesRegex(MODULE.TrancheError, "absent"):
            MODULE.select_jobs(self.schedule, ["job-0007"])

    def test_rejects_duplicate_jobs(self):
        with self.assertRaisesRegex(MODULE.TrancheError, "duplicates"):
            MODULE.select_jobs(self.schedule, ["job-0004", "job-0004"])

    def test_rejects_unsafe_scheduler_id(self):
        schedule = {"jobs": [{"id": "../job-0004", "batch_ids": []}]}
        with self.assertRaisesRegex(MODULE.TrancheError, "unsafe"):
            MODULE.select_jobs(schedule)


if __name__ == "__main__":
    unittest.main()
