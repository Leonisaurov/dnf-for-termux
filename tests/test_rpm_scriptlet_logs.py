import tempfile
import unittest
from pathlib import Path

from scripts.check_rpm_transaction_logs import check


class ScriptletLogTests(unittest.TestCase):
    def test_clean_transaction_and_expected_file_conflict(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "clean.txt"
            log.write_text("[RPM]: 0 elements failed, 0 scripts failed\nfile conflicts with package\n")
            self.assertEqual(check([log]), [])

    def test_zero_elements_does_not_hide_failed_scripts(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "masked.txt"
            log.write_text("[RPM]: 0 elements failed, 2 scripts failed\n")
            self.assertEqual(len(check([log])), 1)

    def test_command_not_found_after_misleading_finished(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "masked.txt"
            log.write_text("Finished %post scriptlet\nupdate-mime-database: command not found\n")
            self.assertEqual(len(check([log])), 1)

    def test_rpm_python_file_lookup_exception_is_not_hidden(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "python-helper.txt"
            log.write_text(
                "Finished %post scriptlet\n"
                "Exception: cannot get content of python-yt-dlp from RPM: not installed\n"
            )
            self.assertEqual(len(check([log])), 1)


if __name__ == "__main__":
    unittest.main()
