import importlib.util
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "stage_apt_source_job", ROOT / "scripts/stage-apt-source-job.py"
)
STAGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STAGE)


class SavedScheduleTests(unittest.TestCase):
    def test_saved_caps_must_match_requested_caps(self):
        limits = {"packages": 16, "deb_bytes": 1024,
                  "single_package_bytes": 8192, "job_deb_bytes": 65536}
        schedule = {"arch": "aarch64", "limits": limits}
        STAGE.validate_saved_schedule(schedule, "aarch64", limits)
        changed = dict(limits, packages=8)
        with self.assertRaisesRegex(SystemExit, "fresh work directory"):
            STAGE.validate_saved_schedule(schedule, "aarch64", changed)

    def test_saved_architecture_must_match(self):
        with self.assertRaisesRegex(SystemExit, "separate work directory"):
            STAGE.validate_saved_schedule({"arch": "x86_64", "limits": {}},
                                          "aarch64", {})

    def test_signed_source_indexes_are_verified_once_per_source_arch_and_config(self):
        canary = type("Canary", (), {})()
        original = Mock(side_effect=lambda source, _cfg, arch, _dir:
                        ([source, arch], {"verified": True}))
        canary.source_packages = original
        calls = STAGE.memoize_verified_source_packages(canary)
        cfg = {"source": "signed"}
        first = canary.source_packages("termux-main", cfg, "aarch64", ROOT / "config")
        again = canary.source_packages("termux-main", cfg, "aarch64", ROOT / "config")
        other_arch = canary.source_packages("termux-main", cfg, "x86_64", ROOT / "config")
        other_source = canary.source_packages("termux-root", cfg, "aarch64", ROOT / "config")
        self.assertEqual(first, again)
        self.assertEqual(first, calls["termux-main", "aarch64", str((ROOT / "config").resolve())])
        self.assertEqual(other_arch[0], ["termux-main", "x86_64"])
        self.assertEqual(other_source[0], ["termux-root", "aarch64"])
        self.assertEqual(original.call_count, 3)


if __name__ == "__main__":
    unittest.main()
