import importlib.machinery
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = importlib.machinery.SourceFileLoader(
    "directory_lifecycle_snapshot", str(ROOT / "scripts/check-directory-lifecycle-snapshot.py")
).load_module()


class DirectoryLifecycleSnapshotTests(unittest.TestCase):
    def test_absent_parent_created_as_empty_directory_fails(self):
        path = "/data/data/com.termux/files/usr/share/games"
        before = {path: {"type": "absent"}}
        after = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        self.assertEqual(len(CHECK.compare(before, after)), 1)

    def test_identical_present_directory_and_foreign_file_pass(self):
        directory = "/data/data/com.termux/files/usr/share/games"
        sentinel = directory + "/.owner-sentinel"
        state = {
            directory: {"type": "directory", "mode": 0o750, "uid": 10001, "gid": 10001},
            sentinel: {"type": "file", "mode": 0o640, "uid": 10001, "gid": 10001,
                       "size": 4, "sha256": "a" * 64},
        }
        self.assertEqual(CHECK.compare(state, state), [])

    def test_preexisting_empty_directory_is_distinct_from_absent_parent(self):
        path = "/data/data/com.termux/files/usr/share/games"
        empty = {path: {"type": "directory", "mode": 0o711, "uid": 10001, "gid": 10001}}
        self.assertEqual(CHECK.compare(empty, dict(empty)), [])
        absent = {path: {"type": "absent"}}
        self.assertEqual(len(CHECK.compare(absent, empty)), 1)

    def test_foreign_sentinel_must_survive_undo(self):
        directory = "/data/data/com.termux/files/usr/share/games"
        sentinel = directory + "/.owner-sentinel"
        before = {
            directory: {"type": "directory", "mode": 0o750, "uid": 10001, "gid": 10001},
            sentinel: {"type": "file", "mode": 0o640, "uid": 10001, "gid": 10001,
                       "size": 4, "sha256": "a" * 64},
        }
        self.assertEqual(len(CHECK.compare(before, {directory: before[directory]})), 1)

    def test_directory_mode_or_owner_change_fails(self):
        path = "/data/data/com.termux/files/usr/share/games"
        before = {path: {"type": "directory", "mode": 0o711, "uid": 10001, "gid": 10001}}
        after = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        self.assertEqual(len(CHECK.compare(before, after)), 1)

    def test_symlink_target_and_replacement_are_distinguished(self):
        path = "/data/data/com.termux/files/usr/share/games"
        link = {path: {"type": "symlink", "uid": 10001, "gid": 10001, "target": "games-real"}}
        changed = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        self.assertEqual(CHECK.compare(link, link), [])
        self.assertEqual(len(CHECK.compare(link, changed)), 1)

    def test_preexisting_non_directory_is_preserved_and_replacement_fails(self):
        path = "/data/data/com.termux/files/usr/share/games"
        file_state = {path: {"type": "file", "mode": 0o600, "uid": 10001, "gid": 10001,
                            "size": 3, "sha256": "c" * 64}}
        self.assertEqual(CHECK.compare(file_state, dict(file_state)), [])
        directory_state = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        self.assertEqual(len(CHECK.compare(file_state, directory_state)), 1)

    def test_two_package_owner_sequence_preserves_remaining_payload_and_flags_final_residue(self):
        directory = "/data/data/com.termux/files/usr/share/games"
        first = directory + "/dnf-shared-parent-a.txt"
        second = directory + "/dnf-shared-parent-b.txt"
        base = {directory: {"type": "absent"}}
        after_both = {
            directory: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001},
            first: {"type": "file", "mode": 0o644, "uid": 10001, "gid": 10001,
                    "size": 4, "sha256": "a" * 64},
            second: {"type": "file", "mode": 0o644, "uid": 10001, "gid": 10001,
                     "size": 4, "sha256": "b" * 64},
        }
        after_first_undo = {directory: after_both[directory], second: after_both[second]}
        after_last_undo = {directory: after_both[directory]}
        self.assertEqual(len(CHECK.compare(after_both, after_first_undo)), 1)
        self.assertEqual(after_first_undo[second], after_both[second])
        # Both package payloads are gone, but an implicit empty parent is not
        # filesystem-equivalent to the initially absent parent.
        self.assertEqual(len(CHECK.compare(base, after_last_undo)), 1)

    def test_failed_install_that_changes_no_paths_passes_but_partial_parent_fails(self):
        path = "/data/data/com.termux/files/usr/share/games"
        base = {path: {"type": "absent"}}
        self.assertEqual(CHECK.compare(base, dict(base)), [])
        partial = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        self.assertEqual(len(CHECK.compare(base, partial)), 1)

    def test_intermediate_path_changes_are_visible_when_each_component_is_snapshotted(self):
        share = "/data/data/com.termux/files/usr/share"
        games = share + "/games"
        before = {
            share: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001},
            games: {"type": "absent"},
        }
        after = {
            share: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001},
            games: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001},
        }
        self.assertEqual([item.split(":", 1)[0] for item in CHECK.compare(before, after)], [games])

    def test_comparison_is_read_only(self):
        path = "/data/data/com.termux/files/usr/share/games"
        before = {path: {"type": "absent"}}
        after = {path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}}
        before_copy, after_copy = json.loads(json.dumps(before)), json.loads(json.dumps(after))
        CHECK.compare(before, after)
        self.assertEqual(before, before_copy)
        self.assertEqual(after, after_copy)

    def test_file_content_change_fails_even_with_same_length(self):
        path = "/data/data/com.termux/files/usr/share/games/.owner-sentinel"
        before = {path: {"type": "file", "mode": 0o640, "uid": 10001, "gid": 10001,
                         "size": 4, "sha256": "a" * 64}}
        after = {path: {"type": "file", "mode": 0o640, "uid": 10001, "gid": 10001,
                        "size": 4, "sha256": "b" * 64}}
        self.assertEqual(len(CHECK.compare(before, after)), 1)

    def test_cli_fails_on_observed_implicit_parent_residue(self):
        path = "/data/data/com.termux/files/usr/share/games"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before = root / "before.json"
            after = root / "after.json"
            before.write_text(json.dumps({"schema": 1, "paths": {path: {"type": "absent"}}}))
            after.write_text(json.dumps({"schema": 1, "paths": {
                path: {"type": "directory", "mode": 0o755, "uid": 10001, "gid": 10001}
            }}))
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/check-directory-lifecycle-snapshot.py"),
                 "--before", str(before), "--after", str(after)],
                capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: filesystem state changed", result.stdout)
        self.assertIn(path, result.stdout)


if __name__ == "__main__":
    unittest.main()
