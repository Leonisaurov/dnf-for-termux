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
