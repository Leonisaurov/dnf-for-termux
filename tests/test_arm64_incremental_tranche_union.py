import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-arm64-incremental-tranche.py"
SPEC = importlib.util.spec_from_file_location("verify_arm64_incremental_tranche", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def row(name, signed_hash):
    return {
        "source": "termux-main",
        "name": name,
        "version": "1.0",
        "architecture": "aarch64",
        "deb_sha256": (name[0] * 64),
        "rpm_filename": f"{name}-1.0-0.aarch64.rpm",
        "rpm_sha256_signed": signed_hash,
        "rpm_size_signed": 123,
        "rpm_signer_fingerprint": "AA" * 20,
    }


class Arm64ExactTrancheUnionTests(unittest.TestCase):
    def manifests(self):
        old, new = row("old", "1" * 64), row("new", "2" * 64)
        prior = {"arch": "aarch64", "artifact_state": "verified-rpms-exact-union",
                 "package_count": 1, "packages": [old]}
        full = {"arch": "aarch64", "package_count": 2, "packages": [old, new]}
        return prior, full, {MODULE.identity(new): new}

    def test_exact_disjoint_union_passes(self):
        prior, full, tranche = self.manifests()
        self.assertEqual(
            MODULE.verify_prior_union(prior, full, tranche, 1),
            {"prior_records": 1, "tranche_records": 1, "union_records": 2},
        )

    def test_missing_prior_identity_fails(self):
        prior, full, tranche = self.manifests()
        full["packages"] = [full["packages"][1]]
        full["package_count"] = 1
        with self.assertRaisesRegex(MODULE.TrancheVerifyError, "exact prior plus tranche"):
            MODULE.verify_prior_union(prior, full, tranche, 1)

    def test_extra_identity_fails(self):
        prior, full, tranche = self.manifests()
        extra = row("other", "3" * 64)
        full["packages"].append(extra)
        full["package_count"] = 3
        with self.assertRaisesRegex(MODULE.TrancheVerifyError, "exact prior plus tranche"):
            MODULE.verify_prior_union(prior, full, tranche, 1)

    def test_duplicate_identity_fails(self):
        prior, full, tranche = self.manifests()
        tranche[MODULE.identity(prior["packages"][0])] = prior["packages"][0]
        with self.assertRaisesRegex(MODULE.TrancheVerifyError, "repeats an exact prior"):
            MODULE.verify_prior_union(prior, full, tranche, 1)

    def test_prior_signed_bytes_cannot_change(self):
        prior, full, tranche = self.manifests()
        full["packages"][0] = dict(full["packages"][0], rpm_sha256_signed="f" * 64)
        with self.assertRaisesRegex(MODULE.TrancheVerifyError, "changes prior rpm_sha256_signed"):
            MODULE.verify_prior_union(prior, full, tranche, 1)


if __name__ == "__main__":
    unittest.main()
