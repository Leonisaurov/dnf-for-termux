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


class PriorUnionTests(unittest.TestCase):
    def row(self, name, digest, rpm_digest):
        return {"source": "termux-main", "name": name, "version": "1-0",
                "architecture": "aarch64", "deb_sha256": digest,
                "rpm_filename": f"{name}-1-0.aarch64.rpm",
                "rpm_sha256_signed": rpm_digest, "rpm_size_signed": 10,
                "rpm_signer_fingerprint": "A" * 40}

    def test_accepts_exact_disjoint_union_and_unchanged_prior_bytes(self):
        old = self.row("old", "1" * 64, "2" * 64)
        new = self.row("new", "3" * 64, "4" * 64)
        prior = {"arch": "aarch64", "package_count": 1, "packages": [old]}
        MODULE.verify_prior_union(prior, {MODULE.identity(old): old, MODULE.identity(new): new},
                                  {MODULE.identity(new): new}, 1)

    def test_rejects_prior_identity_repeated_as_new(self):
        old = self.row("old", "1" * 64, "2" * 64)
        prior = {"arch": "aarch64", "package_count": 1, "packages": [old]}
        with self.assertRaisesRegex(MODULE.VerifyError, "repeats"):
            MODULE.verify_prior_union(prior, {MODULE.identity(old): old},
                                      {MODULE.identity(old): old}, 1)

    def test_rejects_changed_prior_signed_bytes(self):
        old = self.row("old", "1" * 64, "2" * 64)
        changed = {**old, "rpm_sha256_signed": "5" * 64}
        new = self.row("new", "3" * 64, "4" * 64)
        prior = {"arch": "aarch64", "package_count": 1, "packages": [old]}
        with self.assertRaisesRegex(MODULE.VerifyError, "changes prior rpm_sha256_signed"):
            MODULE.verify_prior_union(prior, {MODULE.identity(changed): changed,
                                              MODULE.identity(new): new},
                                      {MODULE.identity(new): new}, 1)


if __name__ == "__main__":
    unittest.main()
