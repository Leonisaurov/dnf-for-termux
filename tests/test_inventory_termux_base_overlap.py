#!/usr/bin/env python3
"""Tests for identity-only Termux base overlap inventory classifications."""
from __future__ import annotations

import hashlib
import importlib.machinery
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/inventory-termux-base-overlap.py"
inventory = importlib.machinery.SourceFileLoader("inventory_termux_base_overlap", str(SCRIPT)).load_module()


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.files = {
            "dpkg-packages.tsv": "libmd\t1.3.0\tx86_64\tinstall ok installed\n",
            "dpkg-files.tsv": "libmd\t1.3.0\tx86_64\t/usr/lib/libmd.so.0\tregular\n",
            "rpm-packages.tsv": "",
            "rpm-files.tsv": "",
        }
        self.source = {
            "architecture": "x86_64", "source_registry": "registry@pin",
            "metadata_coverage_complete": True, "configured_source_count": 1,
            "verified_source_count": 1,
            "source_results": [{"source": "termux-main", "state": "verified", "package_count": 1,
                "key_fingerprint": "A" * 40, "inrelease_sha256": "a" * 64, "index_sha256": "b" * 64,
                "packages": [{"name": "libmd", "version": "1.3.0", "architecture": "x86_64",
                    "sha256": "c" * 64, "size": 100, "filename": "pool/main/libm/libmd.deb"}]}],
        }
        self.prior = {"arch": "x86_64", "source_registry": "registry@pin", "package_count": 1,
            "packages": [{"name": "libmd", "version": "1.3.0", "architecture": "x86_64",
                "source": "termux-main", "deb_sha256": "c" * 64}]}
        self._write_inputs()

    def tearDown(self):
        self.temp.cleanup()

    def _write_inputs(self):
        for name, text in self.files.items():
            (self.root / name).write_text(text)
        (self.root / "sources.json").write_text(json.dumps(self.source))
        (self.root / "prior.json").write_text(json.dumps(self.prior))
        self.output = self.root / "inventory.json"

    def run_inventory(self):
        argv = ["inventory", "--dpkg-packages", str(self.root / "dpkg-packages.tsv"),
            "--dpkg-files", str(self.root / "dpkg-files.tsv"), "--rpm-packages", str(self.root / "rpm-packages.tsv"),
            "--rpm-files", str(self.root / "rpm-files.tsv"), "--signed-indexes", str(self.root / "sources.json"),
            "--prior-manifest", str(self.root / "prior.json"),
            "--prior-manifest-sha256", hashlib.sha256((self.root / "prior.json").read_bytes()).hexdigest(),
            "--expected-prior-package-count", "1",
            "--output", str(self.output)]
        old_argv = sys.argv
        try:
            sys.argv = argv
            with redirect_stdout(StringIO()):
                self.assertEqual(inventory.main(), 0)
        finally:
            sys.argv = old_argv
        return json.loads(self.output.read_text())

    def test_exact_signed_source_is_candidate_but_not_payload_verified(self):
        result = self.run_inventory()
        row = result["packages"][0]
        self.assertEqual(row["classification"], "candidate_for_exact_payload_validation")
        self.assertEqual(row["historical_catalog_source_digest_matches_current"], 1)
        self.assertFalse(row["payload_equivalence_verified"])

    def test_file_overlap_with_existing_rpm_is_separate_review_class(self):
        self.files["rpm-packages.tsv"] = "libmd\t0\t1.3.0\t0\tx86_64\n"
        self.files["rpm-files.tsv"] = "libmd-0:1.3.0-0.x86_64\t/usr/lib/libmd.so.0\n"
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "same_package_name_already_in_rpm_db")
        self.assertEqual(row["non_directory_rpm_path_overlap_count"], 1)

    def test_non_directory_overlap_without_same_name_is_not_called_exact(self):
        self.files["rpm-packages.tsv"] = "filesystem\t0\t1\t1\tx86_64\n"
        self.files["rpm-files.tsv"] = "filesystem-0:1-1.x86_64\t/usr/lib/libmd.so.0\n"
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "non_directory_rpm_path_overlap_requires_review")

    def test_directory_overlap_is_distinguished_from_payload_overlap(self):
        self.files["dpkg-files.tsv"] = "libmd\t1.3.0\tx86_64\t/usr/lib\tdirectory\n"
        self.files["rpm-files.tsv"] = "filesystem-0:1-1.x86_64\t/usr/lib\n"
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "exact_signed_identity_shared_directory_overlap_requires_payload_check")
        self.assertEqual(row["directory_rpm_path_overlap_count"], 1)

    def test_version_drift_and_missing_complete_source_are_distinct(self):
        self.source["source_results"][0]["packages"][0]["version"] = "1.3.1"
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "signed_source_version_or_architecture_drift")
        self.source["source_results"][0]["packages"] = []
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "absent_from_verified_signed_sources")

    def test_different_signed_digests_for_same_identity_are_ambiguous(self):
        second = dict(self.source["source_results"][0])
        second.update(source="termux-x11", key_fingerprint="D" * 40,
                      inrelease_sha256="d" * 64, index_sha256="e" * 64,
                      packages=[dict(self.source["source_results"][0]["packages"][0], sha256="f" * 64)])
        self.source["source_results"].append(second)
        self.source["configured_source_count"] = 2
        self.source["verified_source_count"] = 2
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "ambiguous_signed_source_digest")

    def test_incomplete_source_coverage_never_claims_absent(self):
        self.source["metadata_coverage_complete"] = False
        self.source["verified_source_count"] = 0
        self.source["source_results"][0]["state"] = "unavailable"
        self.source["source_results"][0]["packages"] = []
        self._write_inputs()
        row = self.run_inventory()["packages"][0]
        self.assertEqual(row["classification"], "no_match_in_verified_sources_coverage_incomplete")

    def test_manifest_pin_mismatch_fails_closed(self):
        argv = ["inventory", "--dpkg-packages", str(self.root / "dpkg-packages.tsv"),
            "--dpkg-files", str(self.root / "dpkg-files.tsv"), "--rpm-packages", str(self.root / "rpm-packages.tsv"),
            "--rpm-files", str(self.root / "rpm-files.tsv"), "--signed-indexes", str(self.root / "sources.json"),
            "--prior-manifest", str(self.root / "prior.json"), "--prior-manifest-sha256", "0" * 64,
            "--expected-prior-package-count", "1",
            "--output", str(self.output)]
        old_argv = sys.argv
        try:
            sys.argv = argv
            with redirect_stdout(StringIO()), self.assertRaises(ValueError):
                inventory.main()
        finally:
            sys.argv = old_argv


if __name__ == "__main__":
    unittest.main(verbosity=2)
