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
REBUILD = importlib.machinery.SourceFileLoader(
    "rebuild_arm64_consumer_repos", str(ROOT / "scripts/rebuild-arm64-consumer-repos.py")
).load_module()
REATTEST = importlib.machinery.SourceFileLoader(
    "reattest_arm64_assembled_checkpoint", str(ROOT / "scripts/reattest-arm64-assembled-checkpoint.py")
).load_module()


class ResumeArtifactTests(unittest.TestCase):
    def test_continuation_selector_shell_and_python_argument_counts_match(self):
        workflow = (ROOT / ".github/workflows/dnf-arm64-next-scheduler-continuation.yml").read_text()
        self.assertIn("scripts/select-apt-source-continuation.py annotate", workflow)
        self.assertIn("scripts/select-apt-source-continuation.py select", workflow)

    def test_continuation_selector_cli_writes_selected_jobs_and_checkpoint_hash(self):
        selector = importlib.machinery.SourceFileLoader(
            "select_apt_source_continuation", str(ROOT / "scripts/select-apt-source-continuation.py")
        ).load_module()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            checkpoint = root / "checkpoint.json"
            checkpoint.write_text(json.dumps({"arch": "aarch64", "packages": {"a": {}}}))
            inventory = root / "inventory.json"
            inventory.write_text(json.dumps({"arch": "aarch64", "verified_prior_conversion_keys": ["k"]}))
            schedule = root / "schedule.json"
            schedule.write_text(json.dumps({"arch": "aarch64", "jobs": [
                {"id": f"job-{i:04d}", "deb_download_bytes": 10} for i in range(1, 4)], "totals": {"pending": 3}}))
            selected = root / "selected.txt"
            result = selector.select(schedule, checkpoint, inventory, selected)
            self.assertEqual(selected.read_text(), "job-0001\njob-0002\njob-0003\n")
            saved = json.loads(checkpoint.read_text())
            self.assertEqual(len(saved["plan_sha256"]), 64)
            self.assertEqual(result["verified_prior_conversion_keys"], 1)
            bad_schedule = root / "bad.json"
            bad_schedule.write_text(json.dumps({"arch": "aarch64", "jobs": [
                {"id": f"job-{i:04d}", "deb_download_bytes": 67108865} for i in range(1, 4)]}))
            with self.assertRaisesRegex(ValueError, "exceeds"):
                selector.select(bad_schedule, checkpoint, inventory, selected)

    def test_reattest_keeps_signed_history_but_reports_currently_stale_checkpoint_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            converter = {"target_arch": "aarch64", "policy": "pinned"}
            converter_hash = __import__("hashlib").sha256(
                json.dumps(converter, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            current = {"source": "termux-main", "name": "current", "version": "1-0",
                       "architecture": "aarch64", "deb_sha256": "a" * 64,
                       "rpm_filename": "current.rpm"}
            stale = {"source": "termux-main", "name": "stale", "version": "1-0",
                     "architecture": "aarch64", "deb_sha256": "b" * 64,
                     "rpm_filename": "stale.rpm"}
            cache_root, signed_root = root / "cache", root / "signed"
            cache = cache_root / "termux-main" / "current.rpm"
            signed = signed_root / "termux-main" / "current.rpm"
            cache.parent.mkdir(parents=True); signed.parent.mkdir(parents=True)
            cache.write_bytes(b"cache"); signed.write_bytes(b"signed")
            saved = {**current, "converter_sha256": converter,
                     "rpm_sha256_unsigned": REATTEST.sha256(cache),
                     "snapshot_id": "old"}
            checkpoint = {"arch": "aarch64", "source_registry": "fixture",
                          "converter_sha256": converter, "packages": {
                              "termux-main/current/1-0/aarch64": saved,
                              "termux-main/stale/1-0/aarch64": {**stale, "converter_sha256": converter}}}
            manifest_rows = [{**current, "rpm_sha256_signed": REATTEST.sha256(signed),
                              "rpm_size_signed": signed.stat().st_size}, stale]
            manifest = {"arch": "aarch64", "source_registry": "fixture",
                        "converter_sha256": converter, "package_count": 2, "packages": manifest_rows}
            inventory = {"arch": "aarch64", "source_registry": "fixture",
                         "converter_identity": converter,
                         "source_snapshots": {"termux-main": "fresh"},
                         "root_closures": [{"package_identities": [{
                             "source": "termux-main", "name": "current", "version": "1-0",
                             "architecture": "aarch64", "sha256": "a" * 64}]}]}
            for name, value in (("checkpoint.json", checkpoint), ("manifest.json", manifest),
                                ("inventory.json", inventory)):
                (root / name).write_text(json.dumps(value))
            report = REATTEST.reattest(root / "checkpoint.json", root / "inventory.json",
                                       root / "manifest.json", cache_root, signed_root,
                                       converter_hash, root / "out.json")
            self.assertEqual(report["retained_exact_verified"], 1)
            self.assertEqual(report["checkpoint_rows"], 2)
            self.assertEqual(report["assembled_manifest_rows"], 2)
            self.assertEqual(len(report["stale_or_unreachable"]), 1)
            self.assertEqual(len(json.loads((root / "out.json").read_text())["packages"]), 1)
            checkpoint_path = root / "checkpoint.json"
            inventory_path = root / "inventory.json"
            checkpoint_path.write_text(json.dumps({**checkpoint, "packages": {}}))
            inventory["root_closures"][0]["package_identities"].append({
                "source": "termux-main", "name": "stale", "version": "1-0",
                "architecture": "aarch64", "sha256": "b" * 64})
            inventory_path.write_text(json.dumps(inventory))
            with self.assertRaisesRegex(REATTEST.ReattestError, "current signed identities missing"):
                REATTEST.reattest(checkpoint_path, inventory_path, root / "manifest.json",
                                  cache_root, signed_root, converter_hash, root / "missing.json")
            altered = {**checkpoint, "packages": {
                "termux-main/stale/1-0/aarch64": {**stale, "deb_sha256": "c" * 64,
                                                   "converter_sha256": converter}}}
            checkpoint_path.write_text(json.dumps(altered))
            inventory["root_closures"][0]["package_identities"].pop()
            inventory_path.write_text(json.dumps(inventory))
            with self.assertRaisesRegex(REATTEST.ReattestError, "absent from signed assembled manifest"):
                REATTEST.reattest(checkpoint_path, inventory_path, root / "manifest.json",
                                  cache_root, signed_root, converter_hash, root / "altered.json")
            checkpoint_path.write_text(json.dumps({**checkpoint, "packages": {
                "termux-main/stale/1-0/aarch64/extra": checkpoint["packages"][
                    "termux-main/stale/1-0/aarch64"]}}))
            with self.assertRaisesRegex(REATTEST.ReattestError, "not canonical"):
                REATTEST.reattest(checkpoint_path, inventory_path, root / "manifest.json",
                                  cache_root, signed_root, converter_hash, root / "noncanonical.json")

    def test_assembled_checkpoint_rollforward_requires_exact_signed_and_unsigned_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache_root, signed_root = root / "cache", root / "signed"
            (cache_root / "termux-main").mkdir(parents=True)
            (signed_root / "termux-main").mkdir(parents=True)
            cache = cache_root / "termux-main" / "sample.rpm"
            signed = signed_root / "termux-main" / "sample.rpm"
            cache.write_bytes(b"unsigned exact bytes")
            signed.write_bytes(b"signed exact bytes")
            converter = {"target_arch": "aarch64", "policy": "pinned"}
            identity_hash = __import__("hashlib").sha256(
                json.dumps(converter, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            row = {"source": "termux-main", "name": "sample", "version": "1-0",
                   "architecture": "aarch64", "deb_sha256": "a" * 64,
                   "rpm_filename": "sample.rpm", "rpm_sha256_unsigned": REATTEST.sha256(cache),
                   "converter_sha256": converter, "snapshot_id": "old"}
            signed_row = {**row, "rpm_sha256_signed": REATTEST.sha256(signed),
                          "rpm_size_signed": signed.stat().st_size}
            checkpoint = {"arch": "aarch64", "source_registry": "fixture",
                          "converter_sha256": converter, "packages": {"termux-main/sample/1-0/aarch64": row}}
            inventory = {"arch": "aarch64", "source_registry": "fixture", "converter_identity": converter,
                         "source_snapshots": {"termux-main": "fresh"},
                         "root_closures": [{"package_identities": [{"source": "termux-main",
                             "name": "sample", "version": "1-0", "architecture": "aarch64",
                             "sha256": "a" * 64}]}]}
            manifest = {"arch": "aarch64", "source_registry": "fixture", "package_count": 1,
                        "converter_sha256": converter, "packages": [signed_row]}
            for name, value in (("checkpoint.json", checkpoint), ("inventory.json", inventory),
                                ("manifest.json", manifest)):
                (root / name).write_text(json.dumps(value))
            report = REATTEST.reattest(root / "checkpoint.json", root / "inventory.json",
                root / "manifest.json", cache_root, signed_root, identity_hash, root / "out.json")
            self.assertEqual(report["retained_exact_verified"], 1)
            self.assertEqual(json.loads((root / "out.json").read_text())["packages"][
                "termux-main/sample/1-0/aarch64"]["snapshot_id"], "fresh")
            cache.write_bytes(b"tampered")
            with self.assertRaisesRegex(REATTEST.ReattestError, "unsigned cache hash mismatch"):
                REATTEST.reattest(root / "checkpoint.json", root / "inventory.json",
                    root / "manifest.json", cache_root, signed_root, identity_hash, root / "bad.json")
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

    def _repo_with_metadata(self, root: Path, rpm_bytes: bytes, primary_checksum: str | None = None):
        repo = root / "termux-main"
        (repo / "repodata").mkdir(parents=True)
        rpm_path = repo / "sample-1-0.aarch64.rpm"
        rpm_path.write_bytes(rpm_bytes)
        actual = VERIFY.sha256(rpm_path)
        package_checksum = primary_checksum or actual
        primary = (f'<metadata><package><name>sample</name><arch>aarch64</arch>'
                   f'<version epoch="0" ver="1" rel="0"/>'
                   f'<checksum type="sha256" pkgid="YES">{package_checksum}</checksum>'
                   f'<size package="{len(rpm_bytes)}"/><location href="{rpm_path.name}"/>'
                   f'</package></metadata>').encode()
        compressed = __import__("gzip").compress(primary)
        primary_path = repo / "repodata/primary.xml.gz"
        primary_path.write_bytes(compressed)
        primary_sha = VERIFY.sha256(primary_path)
        (repo / "repodata/repomd.xml").write_text(
            f'<repomd><data type="primary"><checksum type="sha256">{primary_sha}</checksum>'
            f'<location href="repodata/primary.xml.gz"/><size>{len(compressed)}</size></data></repomd>')
        row = {"source": "termux-main", "name": "sample", "version": "1-0",
               "architecture": "aarch64", "deb_sha256": "a" * 64,
               "rpm_filename": rpm_path.name, "rpm_sha256_signed": actual,
               "rpm_size_signed": len(rpm_bytes)}
        return repo, row

    def test_repo_metadata_references_match_exact_rpm_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, row = self._repo_with_metadata(Path(temp), b"signed fixture rpm")
            result = REBUILD.parse_metadata(repo, [row], strict=True)
            self.assertEqual(result["primary_status"], "ok")
            self.assertEqual(result["package_count"], 1)

    def test_repo_metadata_rejects_changed_rpm_checksum(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, row = self._repo_with_metadata(Path(temp), b"actual signed rpm", "0" * 64)
            with self.assertRaisesRegex(REBUILD.RepoError, "does not describe exact assembled RPM bytes"):
                REBUILD.parse_metadata(repo, [row], strict=True)

    def test_repo_metadata_rejects_modified_primary_file(self):
        with tempfile.TemporaryDirectory() as temp:
            repo, row = self._repo_with_metadata(Path(temp), b"signed fixture rpm")
            (repo / "repodata/primary.xml.gz").write_bytes(b"tampered metadata")
            with self.assertRaisesRegex(REBUILD.RepoError, "primary metadata checksum/size mismatch"):
                REBUILD.parse_metadata(repo, [row], strict=True)


if __name__ == "__main__":
    unittest.main()
