from __future__ import annotations

import importlib.util
from pathlib import Path
import stat
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify-rpm-runtime-baseline.py"
SPEC = importlib.util.spec_from_file_location("verify_rpm_runtime_baseline", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class VerifyRpmRuntimeBaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = [
            MODULE.RpmEntry("/prefix/file", stat.S_IFREG | 0o600, "a" * 64, 8, "", "root", "root"),
            MODULE.RpmEntry("/prefix/link", stat.S_IFLNK | 0o777, "", 8, "file", "root", "root"),
            MODULE.RpmEntry("/prefix/dir", stat.S_IFDIR | 0o700, "", 8, "", "root", "root"),
        ]
        self.observed = {
            "/prefix/file": "file:600:10001:10001:" + "a" * 64,
            "/prefix/link": "symlink:777:10001:10001:file",
            "/prefix/dir": "directory:700:10001:10001",
        }

    def test_exact_payload_and_termux_owner_mapping_pass(self) -> None:
        self.assertEqual(MODULE.validate(self.entries, self.observed, 10001, 10001), [])

    def test_partial_inventory_fails(self) -> None:
        self.observed.pop("/prefix/link")
        self.assertTrue(any("missing from runtime snapshot" in e for e in
                            MODULE.validate(self.entries, self.observed, 10001, 10001)))

    def test_edited_file_fails(self) -> None:
        self.observed["/prefix/file"] = "file:600:10001:10001:" + "b" * 64
        self.assertTrue(any("content digest mismatch" in e for e in
                            MODULE.validate(self.entries, self.observed, 10001, 10001)))

    def test_wrong_symlink_target_fails(self) -> None:
        self.observed["/prefix/link"] = "symlink:777:10001:10001:other"
        self.assertTrue(any("symlink target mismatch" in e for e in
                            MODULE.validate(self.entries, self.observed, 10001, 10001)))

    def test_wrong_mode_or_owner_fails(self) -> None:
        self.observed["/prefix/dir"] = "directory:755:10001:10001"
        self.assertTrue(any("mode mismatch" in e for e in
                            MODULE.validate(self.entries, self.observed, 10001, 10001)))
        self.observed["/prefix/dir"] = "directory:700:1000:1000"
        self.assertTrue(any("runtime owner mismatch" in e for e in
                            MODULE.validate(self.entries, self.observed, 10001, 10001)))


if __name__ == "__main__":
    unittest.main()
