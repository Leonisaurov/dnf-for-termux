#!/usr/bin/env python3
"""Focused fail-closed tests for the read-only Termux baseline planner."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "plan_termux_rpm_baseline_registration",
    HERE / "plan-termux-rpm-baseline-registration.py",
)
assert SPEC and SPEC.loader
PLANNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PLANNER)
ENTRY = PLANNER.BASELINE.RpmEntry


class PlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.rpm = self.root / "libmd.rpm"
        self.rpm.write_bytes(b"synthetic signed-RPM fixture identity")
        self.payload = b"exact payload"
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.entry = ENTRY("/usr/lib/libmd.so.0", 0o100644, self.digest, 8, "", "root", "root")
        self.package = "libmd-0:1.3.0-0.x86_64"
        self.source = {
            "source": "termux-main",
            "key_fingerprint": "CC72CF8BA7DBFA0182877D045A897D96E57CF20C",
            "inrelease_sha256": "a" * 64,
            "index_sha256": "b" * 64,
            "packages": {
                "libmd": {
                    "version": "1.3.0",
                    "architecture": "x86_64",
                    "sha256": "c" * 64,
                    "filename": "pool/main/libm/libmd.deb",
                }
            },
        }
        self.observed = {
            self.entry.path: f"file:644:10001:10001:{self.digest}",
        }
        self.owners = {self.entry.path: "unowned"}
        self.record = "libmd\t1.3.0\tx86_64\tinstall ok installed\n"
        self.base_args = dict(
            rpm_path=self.rpm,
            package_label=self.package,
            entries=[self.entry],
            observed=self.observed,
            source_inputs=self.source,
            source_name="termux-main",
            source_key="CC72CF8BA7DBFA0182877D045A897D96E57CF20C",
            expected_deb_sha256="c" * 64,
            expected_release="0",
            dpkg_record_text=self.record,
            dpkg_paths={self.entry.path},
            owners=self.owners,
            installed_nevras=set(),
            rootfs=self.root,
            runtime_uid=10001,
            runtime_gid=10001,
            scriptlets_empty=True,
            rpm_signature_ok=True,
            rpm_signer_fingerprint="A7D91AADCFCDAE25D636B997B05DAAA44F6431AA",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def plan(self, **changes):
        args = dict(self.base_args)
        args.update(changes)
        before = self.rpm.read_bytes()
        result = PLANNER.build_plan(**args)
        self.assertEqual(before, self.rpm.read_bytes(), "planner must not modify payload or RPM DB")
        self.assertFalse(result["writes_performed"])
        return result

    def test_exact_installed_package_is_eligible_read_only(self):
        result = self.plan()
        self.assertEqual(result["status"], "eligible")
        self.assertTrue(result["registration_allowed"])
        self.assertEqual(result["action"], "rpm --justdb --noscripts")

    def test_apt_all_maps_only_to_rpm_noarch_and_dpkg_all(self):
        entry = ENTRY("/share/licenses/example.txt", 0o100644,
                      hashlib.sha256(b"all arch").hexdigest(), 8, "", "root", "root")
        observed = {entry.path: f"file:644:10001:10001:{entry.digest}"}
        source = dict(self.source)
        source["packages"] = {"termux-licenses": {
            "version": "2.2", "architecture": "all", "sha256": "d" * 64,
            "filename": "pool/main/t/termux-licenses.deb",
        }}
        result = self.plan(
            package_label="termux-licenses-0:2.2-0.noarch", entries=[entry], observed=observed,
            source_inputs=source, expected_deb_sha256="d" * 64, expected_release="0",
            dpkg_record_text="termux-licenses\t2.2\tall\tinstall ok installed\n",
            dpkg_paths={entry.path}, owners={entry.path: "unowned"},
        )
        self.assertEqual(result["status"], "eligible")

    def test_exact_signed_package_with_no_base_overlap_is_not_registered(self):
        result = self.plan(
            dpkg_record_text="absent\n",
            dpkg_paths=set(),
            observed={self.entry.path: "absent"},
        )
        self.assertEqual(result["status"], "no_base_overlap")
        self.assertFalse(result["registration_allowed"])
        self.assertIsNone(result["action"])

    def test_partial_overlap_when_dpkg_is_absent_is_rejected(self):
        result = self.plan(
            dpkg_record_text="absent\n",
            dpkg_paths=set(),
            observed={self.entry.path: f"file:644:10001:10001:{self.digest}"},
        )
        self.assertEqual(result["status"], "rejected")
        self.assertIn("DPKG package absent but a candidate payload file already exists: /usr/lib/libmd.so.0", result["errors"])

    def test_absent_package_allows_only_exact_unowned_implicit_directory_ancestors(self):
        directory = ENTRY("/usr/lib", 0o040755, "", 0, "", "root", "root")
        result = self.plan(
            entries=[directory, self.entry],
            observed={"/usr/lib": "directory:755:10001:10001", self.entry.path: "absent"},
            owners={"/usr/lib": "unowned", self.entry.path: "unowned"},
            dpkg_record_text="absent\n",
            dpkg_paths=set(),
        )
        self.assertEqual(result["status"], "no_base_overlap")
        self.assertEqual(result["preexisting_unowned_directory_ancestors"], ["/usr/lib"])
        result = self.plan(
            entries=[directory, self.entry],
            observed={"/usr/lib": "directory:755:10001:10001", self.entry.path: "absent"},
            owners={"/usr/lib": "owned:filesystem-0:1-1.x86_64", self.entry.path: "unowned"},
            dpkg_record_text="absent\n",
            dpkg_paths=set(),
        )
        self.assertEqual(result["status"], "no_base_overlap")
        self.assertEqual(result["preexisting_directory_rpm_owners"], {"/usr/lib": "owned:filesystem-0:1-1.x86_64"})
        result = self.plan(
            entries=[directory, self.entry],
            observed={"/usr/lib": "directory:700:10001:10001", self.entry.path: "absent"},
            owners={"/usr/lib": "unowned", self.entry.path: "unowned"},
            dpkg_record_text="absent\n",
            dpkg_paths=set(),
        )
        self.assertEqual(result["status"], "rejected")

    def test_partial_source_filelist_is_rejected(self):
        result = self.plan(dpkg_paths=set())
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(any("missing RPM payload path" in item for item in result["errors"]))

    def test_source_digest_mismatch_is_rejected(self):
        result = self.plan(expected_deb_sha256="d" * 64)
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(any("DEB digest" in item for item in result["errors"]))

    def test_signed_source_key_mismatch_is_rejected(self):
        result = self.plan(source_key="DD72CF8BA7DBFA0182877D045A897D96E57CF20C")
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(any("source-key fingerprint mismatch" in item for item in result["errors"]))

    def test_dpkg_version_arch_and_install_state_are_fail_closed(self):
        for record in (
            "libmd\t1.3.1\tx86_64\tinstall ok installed\n",
            "libmd\t1.3.0\tall\tinstall ok installed\n",
            "libmd\t1.3.0\tx86_64\tinstall reinstreq half-configured\n",
        ):
            with self.subTest(record=record):
                self.assertEqual(self.plan(dpkg_record_text=record)["status"], "rejected")

    def test_existing_owner_and_duplicate_nevra_are_rejected(self):
        result = self.plan(owners={self.entry.path: "other-0:1-1.x86_64"})
        self.assertEqual(result["status"], "rejected")
        result = self.plan(installed_nevras={self.package})
        self.assertEqual(result["status"], "rejected")

    def test_implicit_directory_ancestor_must_exist_and_be_directory(self):
        directory = self.root / "usr/lib"
        directory.mkdir(parents=True)
        result = self.plan(dpkg_paths={self.entry.path, "/usr/lib"})
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["implicit_directory_ancestors"], ["/usr/lib"])
        result = self.plan(dpkg_paths={self.entry.path, "/unrelated"})
        self.assertEqual(result["status"], "rejected")

    def test_unverified_signature_scriptlet_and_payload_type_mismatch_reject(self):
        self.assertEqual(self.plan(rpm_signature_ok=False)["status"], "rejected")
        self.assertEqual(self.plan(scriptlets_empty=False)["status"], "rejected")
        self.assertEqual(self.plan(observed={self.entry.path: "symlink:777:10001:10001:elsewhere"})["status"], "rejected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
