from __future__ import annotations

import importlib.util
import hashlib
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests/fixtures/termux-debpython-files.py"
PATCH_FILE = ROOT / "compat/termux-python/0001-debpython-rpm-file-list.patch"
HELPER_PATH = "data/data/com.termux/files/usr/lib/python3.14/debpython/files.py"
HELPER_BASE_SHA256 = "5221d5ab1fa1b3657ae0881a9818e0e0eea6dd20c44fbb460fa8a2e2a6728d0c"


class CompletedProcess:
    def __init__(self, status: int, stdout: str = "", stderr: str = ""):
        self.returncode = status
        self._stdout = stdout.encode()
        self._stderr = stderr.encode()

    def communicate(self):
        return self._stdout, self._stderr


class TermuxPythonFileListPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != HELPER_BASE_SHA256:
            raise AssertionError("helper fixture differs from the pinned Termux bootstrap source")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.tree = Path(cls.temporary.name)
        target = cls.tree / HELPER_PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(SOURCE.read_bytes())
        subprocess.run(
            ["patch", "-s", "-d", str(cls.tree), "-p1", "-i", str(PATCH_FILE)],
            check=True,
        )
        stub = types.ModuleType("debpython")
        stub.PUBLIC_DIR_RE = object()
        sys.modules["debpython"] = stub
        spec = importlib.util.spec_from_file_location("patched_debpython_files", target)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    @classmethod
    def tearDownClass(cls):
        sys.modules.pop("debpython", None)
        cls.temporary.cleanup()

    def run_queries(self, responses, manager="apt", package="fixture"):
        calls = []
        responses = [CompletedProcess(0, manager + "\n"), *responses]

        def fake_popen(command, **kwargs):
            calls.append(tuple(command))
            if not responses:
                self.fail(f"unexpected package query: {command!r}")
            response = responses.pop(0)
            if isinstance(response, BaseException):
                raise response
            return response

        with patch.object(self.module, "Popen", side_effect=fake_popen):
            result = list(self.module.from_package(package))
        return result, calls

    def test_installed_dpkg_package_keeps_dpkg_file_inventory(self):
        result, calls = self.run_queries([
            CompletedProcess(0, "installed\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/dpkg_fixture.py\n"),
        ])
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/dpkg_fixture.py"])
        self.assertIn("dpkg-query", calls[1][0])
        self.assertIn("dpkg", calls[2][0])
        self.assertFalse(any(command[0].endswith("/rpm") for command in calls))

    def test_absent_dpkg_package_falls_back_to_confirmed_rpm_inventory(self):
        result, calls = self.run_queries([
            CompletedProcess(1, stderr="dpkg-query: no packages found matching rpm_fixture\n"),
            CompletedProcess(0, "rpm_fixture-1-1.noarch\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/rpm_fixture.py\n"),
        ], package="rpm_fixture")
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/rpm_fixture.py"])
        self.assertIn("-q", calls[2])
        self.assertIn("-ql", calls[3])

    def test_missing_dpkg_query_after_dpkg_removal_falls_back_to_rpm_inventory(self):
        dpkg_query = "/data/data/com.termux/files/usr/bin/dpkg-query"
        missing = FileNotFoundError(2, "No such file or directory", dpkg_query)
        result, calls = self.run_queries([
            missing,
            CompletedProcess(0, "rpm_fixture-1-1.aarch64\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/rpm_fixture.py\n"),
        ], package="rpm_fixture")
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/rpm_fixture.py"])
        self.assertEqual(calls[1][0], dpkg_query)
        self.assertIn("-q", calls[2])
        self.assertIn("-ql", calls[3])

    def test_missing_dpkg_query_does_not_mask_package_absent_from_rpm(self):
        dpkg_query = "/data/data/com.termux/files/usr/bin/dpkg-query"
        missing = FileNotFoundError(2, "No such file or directory", dpkg_query)
        with patch.object(self.module, "Popen", side_effect=[
            CompletedProcess(0, "apt\n"), missing,
            CompletedProcess(1, stderr="package missing is not installed"),
        ]) as popen:
            with self.assertRaisesRegex(Exception, "cannot get content of missing from RPM"):
                list(self.module.from_package("missing"))
        self.assertEqual(popen.call_count, 3)

    def test_partial_dpkg_record_fails_closed_without_rpm_fallback(self):
        responses = [CompletedProcess(0, "unpacked\n")]
        with patch.object(self.module, "Popen", side_effect=[
            CompletedProcess(0, "apt\n"), *responses
        ]) as popen:
            with self.assertRaisesRegex(Exception, "not fully installed"):
                list(self.module.from_package("partial"))
        self.assertEqual(popen.call_count, 2)

    def test_unexpected_dpkg_database_error_fails_closed(self):
        with patch.object(self.module, "Popen", side_effect=[
            CompletedProcess(0, "apt\n"),
            CompletedProcess(2, stderr="dpkg database is locked"),
        ]) as popen:
            with self.assertRaisesRegex(Exception, "cannot query dpkg status"):
                list(self.module.from_package("fixture"))
        self.assertEqual(popen.call_count, 2)

    def test_pacman_package_uses_pacman_and_not_rpm(self):
        result, calls = self.run_queries([
            CompletedProcess(0, "fixture 1-1\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/pacman_fixture.py\n"),
        ], manager="pacman")
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/pacman_fixture.py"])
        self.assertIn("-Qql", calls[2])
        self.assertFalse(any(command[0].endswith("/rpm") for command in calls))

    def test_absent_pacman_package_falls_back_to_rpm_inventory(self):
        result, calls = self.run_queries([
            CompletedProcess(1, stderr="error: package 'rpm_fixture' was not found\n"),
            CompletedProcess(0, "rpm_fixture-1-1.x86_64\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/rpm_fixture.py\n"),
        ], manager="pacman", package="rpm_fixture")
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/rpm_fixture.py"])
        self.assertIn("-Q", calls[1])
        self.assertIn("-q", calls[2])
        self.assertIn("-ql", calls[3])

    def test_dnf_manager_uses_rpm_inventory(self):
        result, calls = self.run_queries([
            CompletedProcess(0, "fixture-1-1.x86_64\n"),
            CompletedProcess(0, "/prefix/lib/python3.14/site-packages/dnf_fixture.py\n"),
        ], manager="dnf")
        self.assertEqual(result, ["/prefix/lib/python3.14/site-packages/dnf_fixture.py"])
        self.assertIn("-q", calls[1])
        self.assertIn("-ql", calls[2])

    def test_uninstalled_in_both_databases_is_an_error(self):
        with patch.object(self.module, "Popen", side_effect=[
            CompletedProcess(0, "apt\n"),
            CompletedProcess(1, stderr="dpkg-query: no packages found matching missing\n"),
            CompletedProcess(1, stderr="package missing is not installed"),
        ]) as popen:
            with self.assertRaisesRegex(Exception, "cannot get content of missing from RPM"):
                list(self.module.from_package("missing"))
        self.assertEqual(popen.call_count, 3)


if __name__ == "__main__":
    unittest.main()
