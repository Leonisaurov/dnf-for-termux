from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "verify_arm64_multijob_tranche",
    ROOT / "scripts/verify_arm64_multijob_tranche.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class SelectedJobIdTests(unittest.TestCase):
    def test_reads_exact_next_job_ids(self):
        state = {"selected_jobs": [{"id": "job-0004"}, {"id": "job-0005"}, {"id": "job-0006"}]}
        self.assertEqual(MODULE.selected_job_ids(state), ["job-0004", "job-0005", "job-0006"])

    def test_rejects_missing_plan(self):
        with self.assertRaisesRegex(MODULE.VerifyError, "no selected scheduler jobs"):
            MODULE.selected_job_ids({})

    def test_rejects_duplicate_jobs(self):
        state = {"selected_jobs": [{"id": "job-0004"}, {"id": "job-0004"}]}
        with self.assertRaisesRegex(MODULE.VerifyError, "duplicate selected job IDs"):
            MODULE.selected_job_ids(state)

    def test_rejects_path_like_job_id(self):
        state = {"selected_jobs": [{"id": "../../job-0004"}]}
        with self.assertRaisesRegex(MODULE.VerifyError, "unsafe or malformed job ID"):
            MODULE.selected_job_ids(state)


if __name__ == "__main__":
    unittest.main()
