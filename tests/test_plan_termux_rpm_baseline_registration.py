import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "plan-termux-rpm-baseline-registration.py"
SPEC = importlib.util.spec_from_file_location("plan_termux_rpm_baseline_registration", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BaselineRegistrationPlannerSourceVersionTests(unittest.TestCase):
    def inputs(self):
        row = {"name": "aosp-libs", "version": "9.0.0-r76-5", "architecture": "x86_64",
               "sha256": "a" * 64, "filename": "pool/main/a/aosp-libs.deb", "size": 100}
        return {"source": "termux-main", "key_fingerprint": "A" * 40,
                "inrelease_sha256": "b" * 64, "index_sha256": "c" * 64,
                "packages": {"aosp-libs": row}}

    def test_canonical_debian_to_rpm_evr_mapping_is_accepted(self):
        package = {"name": "aosp-libs", "epoch": "0", "version": "9.0.0^r76",
                   "release": "5", "arch": "x86_64"}
        errors = MODULE.source_checks(self.inputs(), package, "termux-main", "A" * 40,
                                      "a" * 64, "5")
        self.assertEqual(errors, [])

    def test_raw_debian_version_in_rpm_header_is_rejected(self):
        package = {"name": "aosp-libs", "epoch": "0", "version": "9.0.0-r76-5",
                   "release": "0", "arch": "x86_64"}
        errors = MODULE.source_checks(self.inputs(), package, "termux-main", "A" * 40,
                                      "a" * 64, "0")
        self.assertIn("RPM EVR does not match canonical signed APT version mapping", errors)


if __name__ == "__main__":
    unittest.main()
