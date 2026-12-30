import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check-rpm-bootstrap-directory-modes.py"
SPEC = importlib.util.spec_from_file_location("rpm_bootstrap_directory_modes", SCRIPT)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


class BootstrapDirectoryHeaderGateTests(unittest.TestCase):
    def setUp(self):
        self.baseline = {
            "/data/data/com.termux/files/usr": 0o755,
            "/data/data/com.termux/files/usr/bin": 0o755,
            "/data/data/com.termux/files/usr/share": 0o755,
            "/data/data/com.termux/files/usr/share/doc": 0o755,
        }

    def test_old_wakatime_header_is_rejected_for_all_four_shared_paths(self):
        rows = [(path, 0o040700, "root", "root") for path in self.baseline]
        errors = CHECK.check_entries("wakatime-cli-2.28.5-0.x86_64", rows, self.baseline)
        self.assertEqual(len(errors), 4)
        self.assertTrue(any("/usr/bin" in error for error in errors))

    def test_corrected_header_and_unique_owned_directory_are_accepted(self):
        rows = [(path, 0o040755, "root", "root") for path in self.baseline]
        rows.append(("/data/data/com.termux/files/usr/share/doc/wakatime-cli", 0o040700, "root", "root"))
        self.assertEqual(CHECK.check_entries("wakatime-cli-2.28.5-1.x86_64", rows, self.baseline), [])

    def test_wrong_owner_is_rejected(self):
        rows = [("/data/data/com.termux/files/usr/bin", 0o040755, "nobody", "root")]
        self.assertTrue(CHECK.check_entries("bad-owner", rows, self.baseline))

    def test_rpm_scalar_tag_values_remain_single_values(self):
        self.assertEqual(CHECK.tag_values("root"), ["root"])
        self.assertEqual(CHECK.tag_values(["root", "root"]), ["root", "root"])
        self.assertEqual(CHECK.tag_values(None), [])


if __name__ == "__main__":
    unittest.main()
