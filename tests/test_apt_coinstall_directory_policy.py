import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "verify_apt_coinstall_directory_policy", ROOT / "scripts/verify-apt-coinstall-directory-policy.py"
)
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)


class CoinstallDirectoryPolicyTests(unittest.TestCase):
    def claim(self, name, mode, digest):
        return {"source": "termux-main", "name": name, "version": "1", "architecture": "x86_64",
                "deb_sha256": digest, "source_tar_mode": mode}

    def test_active_policy_is_lane_scoped_and_requires_conflicting_source_identities(self):
        a = self.claim("libelf", "0700", "a" * 64)
        b = self.claim("libdw", "0755", "b" * 64)
        policy = {"schema": 1, "architecture": "x86_64", "source_registry": "fixture",
                  "paths": [{"path": "/prefix/include/elfutils", "claims": [a, b]}]}
        manifest = {"arch": "x86_64", "packages": [
            {key: value for key, value in a.items() if key != "source_tar_mode"},
            {key: value for key, value in b.items() if key != "source_tar_mode"}]}
        active = VERIFY.active_policy(policy, manifest)
        self.assertEqual([row["path"] for row in active["paths"]], ["/prefix/include/elfutils"])
        with self.assertRaisesRegex(ValueError, "absent from the coinstallable manifest"):
            VERIFY.active_policy(policy, {"arch": "x86_64", "packages": [manifest["packages"][0]]})

    def test_tar_mode_parser_distinguishes_0700_and_0755(self):
        self.assertEqual(VERIFY.permission_bits("drwx------"), 0o700)
        self.assertEqual(VERIFY.permission_bits("drwxr-xr-x"), 0o755)
        with self.assertRaisesRegex(ValueError, "expected directory"):
            VERIFY.permission_bits("-rwxr-xr-x")


if __name__ == "__main__":
    unittest.main()
