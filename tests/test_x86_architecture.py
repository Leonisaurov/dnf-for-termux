import importlib.util
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts/termux-apt-to-rpm.py"
SPEC = importlib.util.spec_from_file_location("termux_apt_to_rpm", MODULE_PATH)
assert SPEC and SPEC.loader
CONVERTER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONVERTER)


class ArchitectureClosureTests(unittest.TestCase):
    def test_architecture_restricted_dependency_uses_selected_target(self):
        packages = {
            "root": {
                "Package": "root", "Version": "1", "Architecture": "all",
                "Depends": "x86-helper [x86_64] | arm-helper [aarch64]",
            },
            "x86-helper": {
                "Package": "x86-helper", "Version": "1", "Architecture": "x86_64",
                "Depends": "",
            },
            "arm-helper": {
                "Package": "arm-helper", "Version": "1", "Architecture": "aarch64",
                "Depends": "",
            },
        }
        self.assertEqual(set(CONVERTER.resolve_closure(packages, ["root"], "x86_64")), {"root", "x86-helper"})
        self.assertEqual(set(CONVERTER.resolve_closure(packages, ["root"], "aarch64")), {"root", "arm-helper"})

    def test_architecture_sensitive_scriptlet_uses_x86_64(self):
        with tempfile.TemporaryDirectory() as directory:
            control = Path(directory)
            (control / "postinst").write_text("#!/bin/sh\necho $(dpkg --print-architecture)\n")
            interpreter, body = CONVERTER.scriptlet_parts("swift-runtime-x86-64", control, "postinst", "x86_64")
        self.assertEqual(interpreter, "/system/bin/sh")
        self.assertIn("printf '%s\\n' x86_64", body)


if __name__ == "__main__":
    unittest.main()
