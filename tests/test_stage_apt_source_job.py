import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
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

    def test_continue_mode_records_one_failed_batch_and_keeps_later_independent_work(self):
        class PipelineError(Exception):
            pass

        class CanaryError(Exception):
            pass

        class ConversionError(Exception):
            pass

        def run_batch(_config, _plan, batch_id, *_args):
            if batch_id == "missing":
                raise OSError("signed DEB URL returned 404")
            return {"batch": batch_id, "converted": 1}

        module = SimpleNamespace(
            PipelineError=PipelineError,
            CANARY=SimpleNamespace(CanaryError=CanaryError),
            APT=SimpleNamespace(ConversionError=ConversionError),
            run_batch=run_batch,
        )
        plan = ROOT / "tests" / "stage-job-fixture.json"
        plan.write_text(json.dumps({"batches": [
            {"id": "first", "packages": []},
            {"id": "missing", "packages": [{"source": "termux-tur", "name": "winetricks"}]},
            {"id": "later", "packages": []},
        ]}))
        try:
            completed, failures = STAGE.execute_batches(
                module, ROOT / "config", plan, ["first", "missing", "later"],
                "aarch64", ROOT / "work", ROOT / "out", ROOT / "checkpoint",
                continue_on_batch_error=True,
            )
        finally:
            plan.unlink(missing_ok=True)
        self.assertEqual([row["batch"] for row in completed], ["first", "later"])
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["packages"][0]["name"], "winetricks")


if __name__ == "__main__":
    unittest.main()
