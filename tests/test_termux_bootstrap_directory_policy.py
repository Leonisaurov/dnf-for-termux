import importlib.machinery
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APT = importlib.machinery.SourceFileLoader(
    "termux_apt_converter_policy_test", str(ROOT / "scripts/termux-apt-to-rpm.py")
).load_module()


class BootstrapDirectoryPolicyTests(unittest.TestCase):
    def make_payload(self, root: Path) -> Path:
        payload = root / "payload"
        prefix = payload / "data/data/com.termux/files/usr"
        (prefix / "bin").mkdir(parents=True)
        (prefix / "share/doc/hello-tur").mkdir(parents=True)
        (prefix / "bin/hello-tur").write_text("#!/bin/sh\nprintf 'Hello TUR.\\n'\n")
        (prefix / "bin/hello-tur").chmod(0o700)
        (prefix / "share/doc/hello-tur/copyright").symlink_to("../../LICENSES/GPL-2.0.txt")
        return payload

    def test_omits_only_bootstrap_owned_directories_and_keeps_payload_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            payload = self.make_payload(Path(temporary))
            result = APT.package_paths(payload, set(), "hello-tur", "aarch64")

        self.assertNotIn('"/data/data/com.termux/files/usr"', result)
        self.assertNotIn('"/data/data/com.termux/files/usr/bin"', result)
        self.assertNotIn('"/data/data/com.termux/files/usr/share"', result)
        self.assertNotIn('"/data/data/com.termux/files/usr/share/doc"', result)
        self.assertIn('%dir "/data/data/com.termux/files/usr/share/doc/hello-tur"', result)
        self.assertIn('"/data/data/com.termux/files/usr/bin/hello-tur"', result)
        self.assertIn('"/data/data/com.termux/files/usr/share/doc/hello-tur/copyright"', result)

    def test_policy_is_tied_to_the_qualified_bootstrap_database(self):
        paths = APT.bootstrap_owned_directories("aarch64")
        self.assertEqual(len(paths), 531)
        self.assertIn("/data/data/com.termux/files/usr/bin", paths)
        self.assertIn("/data/data/com.termux/files/usr/share/doc", paths)
        self.assertNotIn("/data/data/com.termux/files/usr/share/doc/hello-tur", paths)

    def test_policy_checksum_drift_fails_closed(self):
        with mock.patch.object(APT, "BOOTSTRAP_OWNED_DIRECTORIES_SHA256", "0" * 64):
            with self.assertRaisesRegex(APT.ConversionError, "policy changed"):
                APT.bootstrap_owned_directories("aarch64")

    def test_unqualified_x86_target_is_rejected_without_using_arm_roster(self):
        with self.assertRaisesRegex(APT.ConversionError, "target x86_64 is unsupported"):
            APT.bootstrap_owned_directories("x86_64")
        with tempfile.TemporaryDirectory() as temporary:
            payload = self.make_payload(Path(temporary))
            with self.assertRaisesRegex(APT.ConversionError, "target x86_64 is unsupported"):
                APT.package_paths(payload, set(), "hello-tur", "x86_64")

    def test_conversion_revision_is_target_specific(self):
        self.assertEqual(len(APT.bootstrap_owned_directories("aarch64")), 531)
        with self.assertRaisesRegex(APT.ConversionError, "target x86_64 is unsupported"):
            APT.conversion_revision("x86_64")

    def test_policy_manifest_checksum_drift_fails_closed(self):
        with mock.patch.object(APT, "BOOTSTRAP_TARGET_POLICY_SHA256", "0" * 64):
            with self.assertRaisesRegex(APT.ConversionError, "target policy changed"):
                APT.bootstrap_owned_directories("aarch64")

    def test_old_conversion_marker_is_not_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "out"
            work = root / "work"
            output.mkdir()
            work.mkdir()
            rpm = output / "hello-tur-0.3-0.aarch64.rpm"
            rpm.write_bytes(b"old conversion fixture")
            package = {"Package": "hello-tur", "SHA256": "source-hash"}
            marker = {
                "source_sha256": "source-hash",
                "rpm_filename": rpm.name,
                "rpm_sha256": APT.sha256(rpm),
            }
            marker_path = APT.marker_path(work, "hello-tur")
            marker_path.parent.mkdir(parents=True)
            marker_path.write_text(json.dumps(marker))

            cached, _ = APT.cached_rpm(package, output, work, "aarch64")
            self.assertIsNone(cached)

            APT.write_marker(work, package, rpm, "aarch64")
            cached, saved = APT.cached_rpm(package, output, work, "aarch64")
            self.assertEqual(cached, rpm)
            self.assertEqual(saved["converter_revision"], APT.conversion_revision("aarch64"))


if __name__ == "__main__":
    unittest.main()
