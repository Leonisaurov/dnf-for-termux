import importlib.util
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
