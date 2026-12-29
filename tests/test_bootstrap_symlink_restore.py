import importlib.util
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / ".github/scripts/restore-bootstrap-symlinks.py"
SPEC = importlib.util.spec_from_file_location("restore_bootstrap_symlinks", MODULE_PATH)
assert SPEC and SPEC.loader
RESTORE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RESTORE)


class BootstrapSymlinkRestoreTests(unittest.TestCase):
    def test_restores_relative_and_termux_absolute_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory) / "usr"
            (prefix / "lib").mkdir(parents=True)
            (prefix / "lib/liblua5.4.so.5.4.9").write_text("library")
            entries = Path(directory) / "SYMLINKS.txt"
            entries.write_text(
                "liblua5.4.so.5.4.9←lib/liblua5.4.so.5.4\n"
                "/data/data/com.termux/files/usr/bin/bash←bin/sh\n"
            )
            self.assertEqual(RESTORE.restore(entries, prefix), 2)
            self.assertEqual((prefix / "lib/liblua5.4.so.5.4").readlink().as_posix(), "liblua5.4.so.5.4.9")
            self.assertEqual((prefix / "bin/sh").readlink().as_posix(), "/data/data/com.termux/files/usr/bin/bash")

    def test_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory) / "usr"
            prefix.mkdir()
            entries = Path(directory) / "SYMLINKS.txt"
            entries.write_text("../outside←../escape\n")
            with self.assertRaises(ValueError):
                RESTORE.restore(entries, prefix)


if __name__ == "__main__":
    unittest.main()
