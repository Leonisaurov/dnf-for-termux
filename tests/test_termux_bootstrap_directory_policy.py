import importlib.machinery
import hashlib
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

    def test_qualified_x86_target_uses_only_its_four_exact_owned_directories(self):
        roster = APT.bootstrap_owned_directories("x86_64")
        self.assertEqual(len(roster), 4)
        self.assertEqual(
            APT.bootstrap_owned_directories_path("x86_64").name,
            "termux-bootstrap-owned-directories-x86_64.txt",
        )
        self.assertIn("/data/data/com.termux/files/usr/share/doc/libpopt", roster)
        self.assertIn("/usr/lib/.build-id", roster)
        self.assertNotIn("/data/data/com.termux/files/usr/bin", roster)
        with tempfile.TemporaryDirectory() as temporary:
            payload = self.make_payload(Path(temporary))
            result = APT.package_paths(payload, set(), "hello-tur", "x86_64")
        self.assertNotIn('%dir "/data/data/com.termux/files/usr/bin"', result)

    def test_x86_shared_baseline_is_separate_complete_filesystem_policy(self):
        modes = APT.bootstrap_shared_directory_modes("x86_64")
        prefix = "/data/data/com.termux/files/usr"
        self.assertEqual(len(modes), 659)
        self.assertEqual(modes[prefix], 0o755)
        self.assertEqual(modes[prefix + "/bin"], 0o755)
        self.assertEqual(modes[prefix + "/share"], 0o755)
        self.assertEqual(modes[prefix + "/share/doc"], 0o755)
        self.assertNotIn(prefix + "/lib/terminfo", modes)
        self.assertEqual(len(APT.bootstrap_owned_directories("x86_64")), 4)

    def test_x86_conversion_omits_shared_dirs_but_keeps_package_specific_dir(self):
        with tempfile.TemporaryDirectory() as temporary:
            payload = self.make_payload(Path(temporary))
            result = APT.package_paths(payload, set(), "hello-tur", "x86_64")
        self.assertNotIn('"/data/data/com.termux/files/usr"', result)
        self.assertNotIn('"/data/data/com.termux/files/usr/bin"', result)
        self.assertNotIn('"/data/data/com.termux/files/usr/share/doc"', result)
        self.assertIn('%dir "/data/data/com.termux/files/usr/share/doc/hello-tur"', result)

    def test_x86_shared_policy_digest_drift_fails_closed(self):
        policy_path = APT.BOOTSTRAP_TARGET_POLICY
        policy = json.loads(policy_path.read_text())
        shared_path = policy_path.parent / policy["targets"]["x86_64"]["shared_directories_file"]
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary) / shared_path.name
            copy.write_bytes(shared_path.read_bytes() + b"/tampered\n")
            policy["targets"]["x86_64"]["shared_directories_file"] = copy.name
            alternate_policy = Path(temporary) / "policy.json"
            alternate_policy.write_text(json.dumps(policy))
            with mock.patch.object(APT, "BOOTSTRAP_TARGET_POLICY", alternate_policy), \
                 mock.patch.object(APT, "BOOTSTRAP_TARGET_POLICY_SHA256", hashlib.sha256(alternate_policy.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(APT.ConversionError, "shared-directory policy changed"):
                    APT.bootstrap_shared_directories("x86_64")

    def test_x86_policy_pins_transaction_qualified_bootstrap_and_rpmdb(self):
        policy = json.loads(APT.BOOTSTRAP_TARGET_POLICY.read_text())['targets']['x86_64']
        self.assertEqual(policy['bootstrap_artifact_run_id'], 52440727171)
        self.assertEqual(policy['bootstrap_artifact_id'], 18108929644)
        self.assertEqual(policy['bootstrap_inner_sha256'],
                         'd10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e')
        self.assertEqual(policy['rpmdb_sha256'],
                         '5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac')
        self.assertEqual(policy['owned_directories_sha256'],
                         'd11faa68b993b8ab75f9e633f5e6891c2d3c8e241119beb3dd89a7a95d283887')
        self.assertEqual(policy['owned_directory_count'], 4)

    def test_conversion_revision_is_target_specific(self):
        self.assertEqual(len(APT.bootstrap_owned_directories("aarch64")), 531)
        self.assertEqual(len(APT.bootstrap_owned_directories("x86_64")), 4)

    def test_coinstall_policy_omits_only_selected_conflicting_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            payload=root/'payload'
            prefix=payload/'data/data/com.termux/files/usr'
            (prefix/'glibc/private').mkdir(parents=True)
            active=root/'active-policy.json'
            active.write_text(json.dumps({'schema':1,'architecture':'x86_64','paths':[
                {'path':'/data/data/com.termux/files/usr/glibc','claims':[
                    {'source_tar_mode':'0700'},{'source_tar_mode':'0755'}]}]}))
            with mock.patch.dict('os.environ', {'TERMUX_X86_COINSTALL_DIRECTORY_POLICY':str(active)}):
                result=APT.package_paths(payload,set(),'isolated-check','x86_64')
                identity=APT.coinstall_directory_policy_identity('x86_64')
            self.assertNotIn('%dir "/data/data/com.termux/files/usr/glibc"',result)
            self.assertIn('%dir "/data/data/com.termux/files/usr/glibc/private"',result)
            self.assertEqual(identity['paths'],['/data/data/com.termux/files/usr/glibc'])
            self.assertEqual(identity['sha256'],hashlib.sha256(active.read_bytes()).hexdigest())

    def test_isolated_source_variant_keeps_its_directory_when_no_coinstall_policy_is_active(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            payload=root/'payload'; (payload/'data/data/com.termux/files/usr/glibc').mkdir(parents=True)
            with mock.patch.dict('os.environ', {}, clear=False):
                import os
                os.environ.pop('TERMUX_X86_COINSTALL_DIRECTORY_POLICY',None)
                result=APT.package_paths(payload,set(),'isolated-check','x86_64')
                identity=APT.coinstall_directory_policy_identity('x86_64')
            self.assertIn('%dir "/data/data/com.termux/files/usr/glibc"',result)
            self.assertEqual(identity,{'sha256':'none','paths':[]})

    def test_coinstall_policy_changes_cache_identity_and_rejects_nonconflict_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            policy=Path(temporary)/'policy.json'
            policy.write_text(json.dumps({'schema':1,'architecture':'x86_64','paths':[
                {'path':'/data/data/com.termux/files/usr/glibc','claims':[
                    {'source_tar_mode':'0700'},{'source_tar_mode':'0755'}]}]}))
            with mock.patch.dict('os.environ',{'TERMUX_X86_COINSTALL_DIRECTORY_POLICY':str(policy)}):
                first=APT.coinstall_directory_policy_identity('x86_64')
                first_revision=APT.conversion_revision('x86_64')
                with self.assertRaisesRegex(APT.ConversionError,'only valid for x86_64'):
                    APT.coinstall_directory_policy_identity('aarch64')
            self.assertEqual(first['paths'],['/data/data/com.termux/files/usr/glibc'])
            policy.write_text(json.dumps({'schema':1,'architecture':'x86_64','paths':[
                {'path':'/data/data/com.termux/files/usr/glibc/bin','claims':[
                    {'source_tar_mode':'0700'},{'source_tar_mode':'0755'}]}]}))
            with mock.patch.dict('os.environ',{'TERMUX_X86_COINSTALL_DIRECTORY_POLICY':str(policy)}):
                second_revision=APT.conversion_revision('x86_64')
            self.assertNotEqual(first_revision,second_revision)
            policy.write_text(json.dumps({'schema':1,'architecture':'x86_64','paths':[
                {'path':'/data/data/com.termux/files/usr/glibc','claims':[
                    {'source_tar_mode':'0700'},{'source_tar_mode':'0700'}]}]}))
            with mock.patch.dict('os.environ',{'TERMUX_X86_COINSTALL_DIRECTORY_POLICY':str(policy)}):
                with self.assertRaisesRegex(APT.ConversionError,'non-conflicting path'):
                    APT.coinstall_directory_policy_identity('x86_64')
        self.assertNotEqual(APT.conversion_revision("aarch64"), APT.conversion_revision("x86_64"))

    def test_coinstall_policy_adds_preflight_only_for_packages_below_shared_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy = root / "policy.json"
            prefix = "/data/data/com.termux/files/usr"
            shared = prefix + "/share/games"
            policy.write_text(json.dumps({"schema": 1, "architecture": "x86_64", "paths": [
                {"path": shared, "claims": [
                    {"source_tar_mode": "0700"}, {"source_tar_mode": "0755"}
                ]}
            ]}))
            payload = root / "payload"
            child = payload / shared.lstrip("/") / "example.dat"
            child.parent.mkdir(parents=True)
            child.write_text("fixture")
            with mock.patch.dict("os.environ", {"TERMUX_X86_COINSTALL_DIRECTORY_POLICY": str(policy)}):
                paths = APT.coinstall_directory_preflight_paths(payload, "x86_64")
                body = APT.coinstall_directory_preflight_body(paths)
                unrelated = root / "unrelated"
                unrelated.mkdir()
                self.assertEqual(APT.coinstall_directory_preflight_paths(unrelated, "x86_64"), [])
            self.assertEqual(paths, [shared])
            self.assertIn("[ -L /data/data/com.termux/files/usr/share ]", body)
            self.assertIn("[ -L /data/data/com.termux/files/usr/share/games ]", body)
            self.assertIn("[ ! -d /data/data/com.termux/files/usr/share/games ]", body)

    def test_coinstall_preflight_covers_dangling_payload_parent_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy = root / "policy.json"
            shared = "/data/data/com.termux/files/usr/share/games"
            policy.write_text(json.dumps({"schema": 1, "architecture": "x86_64", "paths": [
                {"path": shared, "claims": [
                    {"source_tar_mode": "0700"}, {"source_tar_mode": "0755"}
                ]}
            ]}))
            payload = root / "payload"
            parent = payload / shared.lstrip("/")
            parent.parent.mkdir(parents=True)
            parent.symlink_to("missing-target")
            with mock.patch.dict("os.environ", {"TERMUX_X86_COINSTALL_DIRECTORY_POLICY": str(policy)}):
                paths = APT.coinstall_directory_preflight_paths(payload, "x86_64")
            self.assertEqual(paths, [shared])
            self.assertIn("refusing symlink directory component", APT.coinstall_directory_preflight_body(paths))

    def test_coinstall_preflight_emits_a_native_bionic_pre_scriptlet(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            control = root / "control"
            control.mkdir()
            path = "/data/data/com.termux/files/usr/share/games"
            spec = []
            body = APT.coinstall_directory_preflight_body([path])
            APT.add_scriptlet(spec, control, "fixture", "preinst", "pre", "pre", body)
        rendered = "\n".join(spec)
        self.assertIn("%pre -p /system/bin/sh", rendered)
        self.assertIn("refusing symlink directory component", rendered)
        self.assertIn("refusing non-directory component", rendered)
        self.assertIn("/data/data/com.termux/files/usr/share/games", rendered)

    def test_x86_roster_digest_drift_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy = json.loads(APT.BOOTSTRAP_TARGET_POLICY.read_text())
            bad_roster = root / "tampered-x86-roster.txt"
            bad_roster.write_text("/data/data/com.termux/files/usr\n")
            policy["targets"]["x86_64"]["owned_directories_file"] = bad_roster.name
            policy_path = root / "policy.json"
            policy_path.write_text(json.dumps(policy, sort_keys=True))
            with mock.patch.object(APT, "BOOTSTRAP_TARGET_POLICY", policy_path), \
                 mock.patch.object(APT, "BOOTSTRAP_TARGET_POLICY_SHA256", hashlib.sha256(policy_path.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(APT.ConversionError, "directory policy changed"):
                    APT.bootstrap_owned_directories("x86_64")

    def test_unknown_architecture_fails_closed(self):
        with self.assertRaisesRegex(APT.ConversionError, "no verified bootstrap directory policy"):
            APT.bootstrap_owned_directories("armv7l")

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
