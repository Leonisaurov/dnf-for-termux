import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "scan_apt_source_directory_conflicts", ROOT / "scripts/scan-apt-source-directory-conflicts.py"
)
SCAN = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SCAN)


class SourceDirectoryConflictScanTests(unittest.TestCase):
    def test_selected_identities_are_unique_and_complete(self):
        rows = [{"source": "termux-main", "name": "one", "version": "1",
                 "architecture": "x86_64", "sha256": "a" * 64}]
        selected = {"arch": "x86_64", "root_closures": [
            {"package_identities": rows + rows}]}
        self.assertEqual(len(SCAN.selected_identities(selected)), 1)
        with self.assertRaisesRegex(ValueError, "incomplete package identity"):
            SCAN.selected_identities({"arch": "x86_64", "root_closures": [
                {"package_identities": [{"name": "missing"}]}]})

    def test_conflict_paths_must_match_baseline_and_active_policy_exactly(self):
        conflicts = [
            {"path": "/prefix/base", "modes": ["0700", "0755"], "claims": []},
            {"path": "/prefix/shared", "modes": ["0700", "0755"], "claims": []},
        ]
        report = SCAN.validate_conflict_coverage(
            conflicts, {"/prefix/base"}, {"/prefix/shared"})
        self.assertEqual(report["baseline_conflict_paths"], 1)
        self.assertEqual(report["excluded_conflict_paths"], 1)
        with self.assertRaisesRegex(ValueError, "coverage mismatch"):
            SCAN.validate_conflict_coverage(conflicts, {"/prefix/base"}, set())

    def test_bootstrap_baseline_tsv_is_read_as_mode_then_path(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "baseline.tsv"
            path.write_text("# comment\n0755\t/prefix\n0700\t/prefix/data\n")
            self.assertEqual(SCAN.baseline_modes(path), {"/prefix": 0o755, "/prefix/data": 0o700})

    def test_fetch_retry_is_bounded_to_transient_server_errors(self):
        calls = []
        sleeps = []
        def fetcher(url):
            calls.append(url)
            if len(calls) == 1:
                raise RuntimeError("CanaryError: HTTP Error 503: Service Unavailable")
            return b"verified bytes"
        result = SCAN.fetch_with_bounded_retry(fetcher, "https://example.invalid/index",
                                               sleep=sleeps.append)
        self.assertEqual(result, b"verified bytes")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [1])

        calls.clear()
        def permanent(_url):
            calls.append(1)
            raise RuntimeError("HTTP Error 404: Not Found")
        with self.assertRaisesRegex(RuntimeError, "404"):
            SCAN.fetch_with_bounded_retry(permanent, "https://example.invalid/index",
                                          sleep=sleeps.append)
        self.assertEqual(len(calls), 1)

    def test_shared_file_preflight_allows_identical_payload_and_rejects_metadata_or_bytes(self):
        first = {"source": "termux-main", "name": "one", "version": "1",
                 "architecture": "x86_64", "kind": "file", "mode": "0755",
                 "uid": 0, "gid": 0, "linkname": None, "content_sha256": "a" * 64}
        same = {**first, "source": "termux-tur", "name": "two"}
        self.assertEqual(SCAN.find_file_conflicts({"/prefix/bin/tool": [first, same]}), [])
        mode_diff = {**same, "mode": "0700"}
        result = SCAN.find_file_conflicts({"/prefix/bin/tool": [first, mode_diff]})
        self.assertEqual(result[0]["path"], "/prefix/bin/tool")
        byte_diff = {**same, "content_sha256": "b" * 64}
        self.assertEqual(len(SCAN.find_file_conflicts({"/prefix/bin/tool": [first, byte_diff]})), 1)
        link_diff = {**first, "kind": "symlink", "content_sha256": None, "linkname": "other"}
        self.assertEqual(len(SCAN.find_file_conflicts({"/prefix/bin/tool": [first, link_diff]})), 1)


if __name__ == "__main__":
    unittest.main()
