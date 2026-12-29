from __future__ import annotations

import importlib.machinery
import json
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERIFY = importlib.machinery.SourceFileLoader(
    "verify_arm64_resume_artifacts", str(ROOT / "scripts/verify-arm64-resume-artifacts.py")
).load_module()


class ResumeArtifactTests(unittest.TestCase):
    def test_exact_source_identity_partition_rejects_duplicates(self):
        converter = {"target_arch": "aarch64", "policy": "pinned"}
        row = {"source": "termux-main", "name": "sample", "version": "1-0",
               "architecture": "aarch64", "deb_sha256": "a" * 64,
               "rpm_sha256_signed": "b" * 64, "rpm_size_signed": 1,
               "converter_sha256": converter}
        manifest = {"arch": "aarch64", "artifact_state": "rpms-signed-and-hashed",
                    "package_count": 1, "converter_sha256": converter, "packages": [row]}
        self.assertEqual(len(VERIFY.validate_manifest(manifest, 1, "aarch64",
                         VERIFY.canonical_hash(converter))), 1)
        manifest["packages"].append(dict(row))
        manifest["package_count"] = 2
        with self.assertRaisesRegex(VERIFY.BundleError, "duplicate manifest identity"):
            VERIFY.validate_manifest(manifest, 2, "aarch64", VERIFY.canonical_hash(converter))

    def test_final_manifest_uses_per_package_converter_identity(self):
        converter = {"target_arch": "aarch64", "policy": "pinned"}
        row = {"source": "termux-main", "name": "sample", "version": "1-0",
               "architecture": "aarch64", "deb_sha256": "a" * 64,
               "rpm_sha256_signed": "b" * 64, "rpm_size_signed": 1,
               "converter_sha256": converter}
        manifest = {"arch": "aarch64", "artifact_state": "rpms-signed-and-hashed",
                    "package_count": 1, "packages": [row]}
        self.assertEqual(len(VERIFY.validate_manifest(
            manifest, 1, "aarch64", VERIFY.canonical_hash(converter))), 1)

    def test_internal_checksum_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "SHA256SUMS").write_text("0" * 64 + "  ../outside\n")
            with self.assertRaisesRegex(VERIFY.BundleError, "unsafe checksum path"):
                VERIFY.check_sums(root)

    def test_resume_merges_identical_checkpoint_rows_and_rejects_conflicts(self):
        converter = {"target_arch": "aarch64", "policy": "pinned"}
        converter_hash = VERIFY.canonical_hash(converter)
        row = {"source": "termux-main", "name": "sample", "version": "1-0",
               "architecture": "aarch64", "deb_sha256": "a" * 64,
               "rpm_sha256_unsigned": "b" * 64, "converter_sha256": converter}
        checkpoint = {"packages": {"termux-main/sample/1-0/aarch64": dict(row)}}
        VERIFY.merge_checkpoint_rows(checkpoint, {(row["source"], row["name"], row["version"],
                                   row["architecture"], row["deb_sha256"]): row}, converter_hash, 1)
        self.assertEqual(len(checkpoint["packages"]), 1)
        changed = dict(row, rpm_sha256_unsigned="c" * 64)
        with self.assertRaisesRegex(VERIFY.BundleError, "conflicts with verified tranche"):
            VERIFY.merge_checkpoint_rows(checkpoint, {(row["source"], row["name"], row["version"],
                                       row["architecture"], row["deb_sha256"]): changed}, converter_hash, 1)

    def test_header_audit_uses_exact_531_path_roster(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rpm_file = root / "sample.rpm"
            rpm_file.write_bytes(b"fixture")
            roster = root / "roster.txt"
            paths = ["/data/data/com.termux/files/usr"] + [f"/data/data/com.termux/files/usr/lib/p{i}" for i in range(530)]
            roster.write_text("\n".join(paths) + "\n")
            class Header(dict):
                pass
            header = Header({"files": [paths[0], "/data/data/com.termux/files/usr/bin/sample"],
                             "modes": [stat.S_IFDIR | 0o700, stat.S_IFREG | 0o755],
                             "name": "sample", "version": "1", "release": "0", "arch": "aarch64"})
            fake = types.SimpleNamespace(
                RPMTAG_FILENAMES="files", RPMTAG_FILEMODES="modes", RPMTAG_NAME="name",
                RPMTAG_VERSION="version", RPMTAG_RELEASE="release", RPMTAG_ARCH="arch",
                _RPMVSF_NOSIGNATURES=1, _RPMVSF_NODIGESTS=2,
                error=type("RpmError", (Exception,), {}),
                TransactionSet=lambda: types.SimpleNamespace(
                    setVSFlags=lambda _flags: None, hdrFromFdno=lambda _fd: header),
            )
            old = sys.modules.get("rpm")
            sys.modules["rpm"] = fake
            try:
                report = VERIFY.audit_bootstrap_directories([rpm_file], roster)
            finally:
                if old is None:
                    del sys.modules["rpm"]
                else:
                    sys.modules["rpm"] = old
            self.assertEqual(report, [{"rpm": "sample-1-0.aarch64", "path": paths[0], "mode_octal": "40700"}])


if __name__ == "__main__":
    unittest.main()
