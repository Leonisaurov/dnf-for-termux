import gzip
import hashlib
import importlib.util
import json
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import urllib.parse
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fetch_state = load_module("fetch_rpm_repo_state", "scripts/fetch-rpm-repo-state.py")
resolve_stack = load_module("resolve_project_stack", "scripts/resolve-project-stack.py")
repo_paths = load_module("rpm_repo_paths", "scripts/rpm_repo_paths.py")
verify_keyring = load_module("verify_repo_keyring", "scripts/verify-repo-keyring.py")
file_conflicts = load_module("check_rpm_file_conflicts", "scripts/check-rpm-file-conflicts.py")
verify_bootstrap_rpmdb = load_module("verify_bootstrap_rpmdb", "scripts/verify-bootstrap-rpmdb.py")
verify_project_stack = load_module("verify_project_stack_nevra", "scripts/verify-project-stack-nevra.py")


class BootstrapWiringTests(unittest.TestCase):
    def test_bootstrap_reuses_only_pinned_key_bytes_and_requires_catalog(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        self.assertEqual(script.count('curl -fL "$repo_base/termux-rpm.gpg"'), 1)
        self.assertIn('--require-complete-catalog \\', script)
        populate = script.split("populate_rpmdb() {", 1)[1].split("# --- PASO 7:", 1)[0]
        self.assertNotIn("curl", populate)
        self.assertIn('$SUDO rpm --root "$ROOTFS" --dbpath "$DBREL" --import "$WORK/termux-rpm.gpg"', populate)

    def test_repo_full_keeps_legacy_catalog_fallback_and_default_nine_stack(self):
        workflow = (ROOT / ".github/workflows/repo-full.yml").read_text()
        self.assertIn("--catalog previous/catalog.json", workflow)
        self.assertNotIn("--require-complete-catalog", workflow)
        self.assertEqual(len(resolve_stack.STACK), 9)

    def test_qualification_workflow_is_read_only_secret_free_and_artifact_only(self):
        workflow = (ROOT / ".github/workflows/bootstrap-qualification.yml").read_text()
        self.assertIn("pull_request:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("contents: read", workflow)
        self.assertIn("actions/upload-artifact@v4", workflow)
        self.assertNotIn("secrets.", workflow)
        self.assertNotIn("gh release", workflow)

    def test_preflight_precedes_scoped_replacefiles_and_signing_uses_fingerprint(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        preflight = script.index('scripts/check-rpm-file-conflicts.py')
        install = script.index('rpm -ivh --root "$ROOTFS"')
        self.assertLess(preflight, install)
        self.assertIn("--replacefiles", script[install:install + 250])
        self.assertIn('"$RPM_SIGNING_FINGERPRINT" "$gpg_bin"', script)

    def test_bootstrap_checkpoints_and_reopens_the_extracted_rpmdb(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        cleanup = script.split("cleanup_rpmdb() {", 1)[1].split("# --- PASO 9:", 1)[0]
        verify = script.split("verify_outputs() {", 1)[1].split("# --- PASO 14:", 1)[0]
        self.assertIn('db="$dbdir/rpmdb.sqlite"', cleanup)
        self.assertIn("PRAGMA wal_checkpoint(TRUNCATE)", cleanup)
        self.assertNotIn('rm -f "$dbdir/Packages.sqlite-wal"', cleanup)
        self.assertIn('rpm -qa --root "$archive_root" --dbpath "$DBREL"', verify)
        self.assertIn('scripts/verify-bootstrap-rpmdb.py', verify)
        self.assertLess(verify.index('scripts/verify-bootstrap-rpmdb.py'), verify.index('archive_count='))

    def test_bootstrap_checks_project_fmt_abi_on_extracted_archive(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        verify = script.split("verify_outputs() {", 1)[1].split("# --- PASO 14:", 1)[0]
        abi_check = 'scripts/verify-bootstrap-elf-abi.py' in verify
        self.assertTrue(abi_check)
        self.assertLess(verify.index('unzip -q "$zipfile"'), verify.index("verify-bootstrap-elf-abi.py"))

    def test_weekly_stack_resolution_fails_closed_on_recipe_nevra_drift(self):
        resolver = (ROOT / "scripts/resolve-project-stack.py").read_text()
        workflow = (ROOT / ".github/workflows/repo-full.yml").read_text()
        self.assertIn("recipe_nevra_matches", resolver)
        self.assertIn("published {name} RPM NEVRA", resolver)
        self.assertIn("scripts/resolve-project-stack.py", workflow)
        self.assertIn("TERMUX_PKG_REVISION=2", (ROOT / "packages/dnf5/build.sh").read_text())
        self.assertIn("verify-project-stack-nevra.py", workflow)

    def test_x86_signed_staging_bundle_upload_precedes_runtime_gates(self):
        workflow = (ROOT / ".github/workflows/dnf-x86_64-catalog-qualification.yml").read_text()
        staging = workflow.split("- name: Prepare immutable x86 staging bundle before runtime gates", 1)[1]
        staging = staging.split("- name: Download exact qualified x86 bootstrap artifact", 1)[0]
        self.assertLess(
            workflow.index("- name: Upload immutable signed x86 staging bundle"),
            workflow.index("- name: Build PRoot runtime and overlay the pinned bootstrap"),
        )
        for required in (
            "source-manifest-signed.json", "x86-catalog-public.asc",
            "unsigned-cache", "checkpoints", "qualification-status.json",
            "source-index-snapshots",
            "'runtime_status':'not_yet_run'", "'release_status':'not_released'",
        ):
            self.assertIn(required, staging)
        self.assertNotIn("x86-fixture-gpg", staging)
        self.assertGreaterEqual(workflow.count("--source-snapshot-dir \"$work/source-index-snapshots\""), 2)

    def test_known_proot_dbus_ipc_failure_is_not_repeated_but_undo_runs(self):
        workflow = (ROOT / ".github/workflows/dnf-x86_64-catalog-qualification.yml").read_text()
        self.assertIn("not-run: prior pinned PRoot AF_UNIX listen returned Permission denied", workflow)
        self.assertNotIn("dbus-daemon --session --fork", workflow)
        dbus = workflow.split("not-run: prior pinned PRoot AF_UNIX listen returned Permission denied", 1)[1]
        self.assertIn('history undo "$dbus_history_id"', dbus)
        self.assertIn("dnf_coinstall install libx11-glibc", dbus)
        self.assertIn("D-Bus ListNames remains unqualified", dbus)

    def test_x86_catalog_manifest_requires_selected_current_prior_rows_only(self):
        workflow = (ROOT / ".github/workflows/dnf-x86_64-catalog-qualification.yml").read_text()
        self.assertIn("current_source_prior=prior_expected & current_signed_index_identities", workflow)
        self.assertIn("selected_current_prior", workflow)
        self.assertIn("len(selected_current_prior)!=len(included_selected_prior)", workflow)
        self.assertNotIn("current_source_prior.issubset(staged_identities)", workflow)
        self.assertIn("'historical_identities_included':len(prior_expected)", workflow)
        self.assertNotIn("'historical_identities_included':len(expected)", workflow)
        self.assertIn("stale_historical_count", workflow)
        self.assertNotIn("exact prior 519 RPM identities missing from staged outputs", workflow)

    def test_staged_stack_verifier_rejects_revision_one_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            recipes = root / "packages" / "dnf5"
            recipes.mkdir(parents=True)
            (recipes / "build.sh").write_text("TERMUX_PKG_VERSION=5.4.2.1\nTERMUX_PKG_REVISION=2\n")
            rpm_path = root / "dnf5-5.4.2.1-1.aarch64.rpm"
            rpm_path.touch()
            with patch.object(
                verify_project_stack.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0, stdout="dnf5|5.4.2.1|1|aarch64", stderr=""),
            ):
                with self.assertRaisesRegex(verify_project_stack.VerificationError, "recipe dnf5-5.4.2.1-2"):
                    verify_project_stack.verify(root, root / "packages", "aarch64", ("dnf5",))

    def test_runtime_e2e_checks_pinned_key_tamper_and_nevra_inventory(self):
        harness = (ROOT / ".github/scripts/dnf-bionic-e2e.sh").read_text()
        self.assertIn("gpg-pubkey-6aa25ec9-", harness)
        self.assertIn("rpm -K", harness)
        self.assertIn("printf x >>", harness)
        self.assertIn("installed NEVRA inventory restoration", harness)
        self.assertNotIn("--nogpgcheck", harness)

    def test_dnf5_build_pins_exact_termux_fmt_header_and_library(self):
        recipe = (ROOT / "packages/dnf5/build.sh").read_text()
        self.assertIn("TERMUX_PKG_REVISION=2", recipe)
        self.assertIn('fmt_version" = "120201"', recipe)
        self.assertIn("69af049b3bdb13b1c233970398660a149f2792f17e3d436f36a5d1cc4315345b", recipe)
        self.assertIn("997f94d81413e5ec382902944f09661814a5d5b1d9b8a5549c06130ef5645c66", recipe)

    def test_dnf_project_rpm_override_is_hash_and_signature_checked(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        override = script.split("apply_project_rpm_override() {", 1)[1].split("# --- PASO 6:", 1)[0]
        self.assertIn('sha256sum "$PROJECT_RPM_OVERRIDE"', override)
        self.assertIn('rpm -K --define "_dbpath $HOME/rpmdb" "$PROJECT_RPM_OVERRIDE"', override)
        self.assertIn("dnf5-*.aarch64", override)
        self.assertIn('download_project_rpms\n  apply_project_rpm_override\n  populate_rpmdb', script)
        self.assertIn('rpm --root "$ROOTFS" --dbpath "$DBREL" --import "$PROJECT_RPM_OVERRIDE_KEY"', script)

    def test_project_repo_key_is_imported_before_local_rpm_signature_checks(self):
        script = (ROOT / "scripts/generate-bootstrap-dnf5.sh").read_text()
        download = script.split("download_project_rpms() {", 1)[1].split("# Replace exactly one project RPM", 1)[0]
        pin = download.index("scripts/verify-repo-keyring.py")
        rpm_import = download.index('rpm --define "_dbpath $HOME/rpmdb" --import "$repo_state/termux-rpm.gpg"')
        signature_check = download.index('rpm -K --define "_dbpath $HOME/rpmdb" "$WORK/rpms-project/"*.rpm')
        self.assertLess(pin, rpm_import)
        self.assertLess(rpm_import, signature_check)


class PublishedRepodataTests(unittest.TestCase):
    def test_single_line_repomd_with_three_locations_and_mixed_href_forms(self):
        opened = {
            "primary": b'<metadata xmlns="http://linux.duke.edu/metadata/common"/>',
            "filelists": b'<filelists/>',
            "other": b'<otherdata/>',
        }
        hrefs = {
            "primary": "repodata/primary.xml.gz",
            "filelists": "/repodata/filelists.xml",
            "other": "https://repo.example.test/repodata/other.xml",
        }
        payloads = {
            "primary": gzip.compress(opened["primary"]),
            "filelists": opened["filelists"],
            "other": opened["other"],
        }
        data = []
        for kind in ("primary", "filelists", "other"):
            payload = payloads[kind]
            data.append(
                f'<data type="{kind}"><checksum type="sha256">{hashlib.sha256(payload).hexdigest()}</checksum>'
                f'<open-checksum type="sha256">{hashlib.sha256(opened[kind]).hexdigest()}</open-checksum>'
                f'<location href="{hrefs[kind]}" /></data>'
            )
        repomd = ('<repomd xmlns="http://linux.duke.edu/metadata/repo">' + ''.join(data) + '</repomd>').encode()
        downloaded = {}

        def fake_download(url, target):
            if url.endswith("repodata/repomd.xml"):
                content = repomd
            elif url.endswith("repodata/repomd.xml.asc"):
                content = b"fixture signature"
            else:
                kind = next(k for k, href in hrefs.items() if url == urllib.parse.urljoin("https://repo.example.test/repo/", href))
                content = payloads[kind]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            downloaded[url] = target

        args = SimpleNamespace(baseurl="https://repo.example.test/repo", output="repodata-fixture")
        with tempfile.TemporaryDirectory() as temp, patch.object(fetch_state, "download", fake_download), patch.object(
            fetch_state.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr="", stdout="")
        ):
            args.output = str(Path(temp) / "repo")
            fetch_state.fetch(args)
            self.assertEqual(len(downloaded), 5)
            self.assertTrue((Path(args.output) / "repodata/repomd.xml").is_file())

    def test_metadata_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            for href in ("../outside.xml", "/repodata/../../outside.xml", "https://cdn.test/../outside.xml"):
                with self.assertRaises(repo_paths.RepoPathError):
                    repo_paths.local_metadata_path(Path(temp), href)

    def test_malformed_repomd_fails_closed(self):
        args = SimpleNamespace(baseurl="https://repo.example.test", output="unused")
        with tempfile.TemporaryDirectory() as temp, patch.object(
            fetch_state, "download", lambda url, target: target.write_text("<repomd>")
        ), patch.object(fetch_state.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr="", stdout="")):
            args.output = str(Path(temp) / "repo")
            with self.assertRaises(ET.ParseError):
                fetch_state.fetch(args)


class ExtractedRpmdbTests(unittest.TestCase):
    def create_db(self, path, count=3):
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE Packages (hnum INTEGER PRIMARY KEY, blob BLOB)")
        connection.executemany(
            "INSERT INTO Packages (hnum, blob) VALUES (?, X'00')",
            [(index,) for index in range(1, count + 1)],
        )
        connection.commit()
        connection.close()

    def test_valid_extracted_rpmdb_count_and_integrity_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "rpmdb.sqlite"
            self.create_db(database)
            self.assertEqual(verify_bootstrap_rpmdb.verify(database, 3), 3)

    def test_wrong_database_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "Packages.sqlite"
            self.create_db(database)
            with self.assertRaisesRegex(verify_bootstrap_rpmdb.RpmdbError, "unexpected RPM database"):
                verify_bootstrap_rpmdb.verify(database, 3)

    def test_empty_database_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "rpmdb.sqlite"
            database.touch()
            with self.assertRaisesRegex(verify_bootstrap_rpmdb.RpmdbError, "empty RPM database"):
                verify_bootstrap_rpmdb.verify(database, 0)

    def test_database_with_uncheckpointed_wal_sidecar_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "rpmdb.sqlite"
            connection = sqlite3.connect(database)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE Packages (hnum INTEGER PRIMARY KEY, blob BLOB)")
            connection.execute("INSERT INTO Packages VALUES (1, X'00')")
            connection.commit()
            self.assertTrue(Path(str(database) + "-wal").exists())
            with self.assertRaisesRegex(verify_bootstrap_rpmdb.RpmdbError, "sidecar remains"):
                verify_bootstrap_rpmdb.verify(database, 1)
            connection.close()


class ProjectStackSelectionTests(unittest.TestCase):
    def setUp(self):
        self.expected = "a" * 64
        self.official_conflict = self.package("rpm", "b" * 64, "official/rpm-4.rpm")
        self.project = self.package("rpm", self.expected, "project/rpm-5.rpm")
        self.root = ET.fromstring(f"<metadata>{self.official_conflict}{self.project}</metadata>")

    @staticmethod
    def package(name, digest, href, arch="aarch64"):
        return (
            f'<package><name>{name}</name><arch>{arch}</arch><version ver="5" rel="1"/>'
            f'<checksum type="sha256">{digest}</checksum><location href="{href}"/></package>'
        )

    def test_selects_catalog_identity_instead_of_official_basename_collision(self):
        href = resolve_stack.select_project_href(self.root, "rpm", "aarch64", self.expected, "", "", True)
        self.assertEqual(href, "project/rpm-5.rpm")
        self.assertEqual(
            urllib.parse.urljoin("https://repo.example.test/rpm/", href),
            "https://repo.example.test/rpm/project/rpm-5.rpm",
        )

    def test_accepts_absolute_repository_href(self):
        root = ET.fromstring(f"<metadata>{self.package('rpm', self.expected, 'https://cdn.example.test/rpm-5.rpm')}</metadata>")
        href = resolve_stack.select_project_href(root, "rpm", "aarch64", self.expected, "", "", True)
        self.assertEqual(urllib.parse.urljoin("https://repo.example.test/rpm/", href), "https://cdn.example.test/rpm-5.rpm")

    def test_duplicate_exact_identity_fails_closed(self):
        root = ET.fromstring(f"<metadata>{self.project}{self.project}</metadata>")
        with self.assertRaisesRegex(resolve_stack.StackError, "found 2"):
            resolve_stack.select_project_href(root, "rpm", "aarch64", self.expected, "", "", True)

    def test_catalog_checksum_does_not_allow_stale_nevra_after_recipe_bump(self):
        old = ET.fromstring(self.package("rpm", self.expected, "project/rpm-5.rpm"))
        with self.assertRaisesRegex(resolve_stack.StackError, "published rpm RPM NEVRA 5-1 differs from recipe 5-2"):
            resolve_stack.select_project_href(
                ET.fromstring(f"<metadata>{ET.tostring(old, encoding='unicode')}</metadata>"),
                "rpm", "aarch64", self.expected, "5", "2", True
            )

    def test_missing_or_wrong_checksum_fails_closed(self):
        for root in (
            ET.fromstring("<metadata/>"),
            ET.fromstring(f"<metadata>{self.package('rpm', 'c' * 64, 'project/rpm.rpm')}</metadata>"),
        ):
            with self.assertRaisesRegex(resolve_stack.StackError, "found 0"):
                resolve_stack.select_project_href(root, "rpm", "aarch64", self.expected, "", "", True)

    def test_non_sha256_checksum_fails_closed(self):
        root = ET.fromstring(f"<metadata>{self.package('rpm', self.expected, 'project/rpm.rpm').replace('type=\"sha256\"', 'type=\"sha1\"')}</metadata>")
        with self.assertRaisesRegex(resolve_stack.StackError, "found 0"):
            resolve_stack.select_project_href(root, "rpm", "aarch64", self.expected, "", "", True)

    def test_resolve_handles_root_relative_and_absolute_primary_href_end_to_end(self):
        rpm_payload = b"fixture rpm bytes"
        rpm_digest = hashlib.sha256(rpm_payload).hexdigest()
        primary = ET.fromstring(self.package("rpm", rpm_digest, "/rpm/rpm-5.rpm"))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            (repo / "repodata").mkdir(parents=True)
            primary_doc = ET.Element("metadata")
            primary_doc.append(primary)
            primary_bytes = gzip.compress(ET.tostring(primary_doc))
            (repo / "repodata" / "primary.xml.gz").write_bytes(primary_bytes)
            recipes = root / "packages" / "rpm"
            recipes.mkdir(parents=True)
            (recipes / "build.sh").write_text('TERMUX_PKG_VERSION=5\nTERMUX_PKG_REVISION=1\n')
            catalog = root / "catalog.json"
            catalog.write_text(json.dumps({"project_packages": {"rpm": {"rpm_sha256": rpm_digest}}}))

            for href in (
                "repodata/primary.xml.gz",
                "/repodata/primary.xml.gz",
                "https://cdn.example.test/repodata/primary.xml.gz",
            ):
                repomd = ET.Element("repomd")
                data = ET.SubElement(repomd, "data", {"type": "primary"})
                ET.SubElement(data, "location", {"href": href})
                (repo / "repodata" / "repomd.xml").write_bytes(ET.tostring(repomd))
                args = SimpleNamespace(
                    baseurl="https://repo.example.test/rpm",
                    repodata_dir=str(repo),
                    catalog=str(catalog),
                    recipes=str(root / "packages"),
                    output=str(root / "out"),
                    arch="aarch64",
                    stack=("rpm",),
                    require_complete_catalog=True,
                )

                def fake_download(url, target):
                    self.assertTrue(url.endswith("/rpm/rpm-5.rpm"))
                    target.write_bytes(rpm_payload)

                with patch.object(resolve_stack, "download", fake_download):
                    resolve_stack.resolve(args)
                self.assertEqual((root / "out" / "rpm-5.rpm").read_bytes(), rpm_payload)
                (root / "out" / "rpm-5.rpm").unlink()

            repomd = ET.Element("repomd")
            data = ET.SubElement(repomd, "data", {"type": "primary"})
            ET.SubElement(data, "location", {"href": "../../outside.xml"})
            (repo / "repodata" / "repomd.xml").write_bytes(ET.tostring(repomd))
            with self.assertRaisesRegex(resolve_stack.StackError, "unsafe RPM metadata location"):
                resolve_stack.resolve(args)

    def test_empty_legacy_catalog_uses_recipes_unless_required(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            (repo / "repodata").mkdir(parents=True)
            (repo / "repodata" / "repomd.xml").write_text(
                '<repomd><data type="primary"><location href="repodata/primary.xml"/></data></repomd>'
            )
            digest = hashlib.sha256(b"rpm").hexdigest()
            (repo / "repodata" / "primary.xml").write_text(
                f"<metadata>{self.package('rpm', digest, 'rpm.rpm')}</metadata>"
            )
            recipes = root / "packages" / "rpm"
            recipes.mkdir(parents=True)
            (recipes / "build.sh").write_text('TERMUX_PKG_VERSION=5\nTERMUX_PKG_REVISION=1\n')
            catalog = root / "catalog.json"
            catalog.write_text('{"schema":1,"packages":{},"project_packages":{}}')
            args = SimpleNamespace(
                baseurl="https://repo.example.test/rpm",
                repodata_dir=str(repo),
                catalog=str(catalog),
                recipes=str(root / "packages"),
                output=str(root / "out"),
                arch="aarch64",
                stack=("rpm",),
                require_complete_catalog=False,
            )
            with patch.object(resolve_stack, "download", lambda url, target: target.write_bytes(b"rpm")):
                resolve_stack.resolve(args)
            args.require_complete_catalog = True
            with self.assertRaisesRegex(resolve_stack.StackError, "lacks stack packages"):
                resolve_stack.resolve(args)
        self.assertEqual(len(resolve_stack.STACK), 9)


class PinnedKeyringTests(unittest.TestCase):
    def test_wrong_signer_is_rejected_when_bundle_also_contains_pinned_key(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            pinned_home, extra_home, mixed_home, pinned_only_home = (
                base / name for name in ("pinned", "extra", "mixed", "pinned-only")
            )
            for home in (pinned_home, extra_home, mixed_home, pinned_only_home):
                home.mkdir(mode=0o700)

            def generate(home, uid):
                subprocess.run(
                    ["gpg", "--homedir", str(home), "--batch", "--pinentry-mode", "loopback",
                     "--passphrase", "", "--quick-generate-key", uid, "rsa2048", "sign", "0"],
                    check=True, capture_output=True, text=True,
                )
                return verify_keyring.primary_fingerprints(str(home))[0]

            pinned_fpr = generate(pinned_home, "Pinned Fixture <pinned@example.test>")
            subprocess.run(
                ["gpg", "--homedir", str(pinned_home), "--batch", "--pinentry-mode", "loopback",
                 "--passphrase", "", "--quick-add-key", pinned_fpr, "ed25519", "sign", "0"],
                check=True, capture_output=True, text=True,
            )
            generate(extra_home, "Extra Fixture <extra@example.test>")
            pinned_public = subprocess.run(
                ["gpg", "--homedir", str(pinned_home), "--batch", "--armor", "--export"],
                check=True, capture_output=True,
            ).stdout
            extra_public = subprocess.run(
                ["gpg", "--homedir", str(extra_home), "--batch", "--armor", "--export"],
                check=True, capture_output=True,
            ).stdout
            bundle = base / "bundle.asc"
            bundle.write_bytes(pinned_public + extra_public)
            (base / "pinned.asc").write_bytes(pinned_public)
            subprocess.run(
                ["gpg", "--homedir", str(mixed_home), "--batch", "--import", str(bundle)],
                check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["gpg", "--homedir", str(pinned_only_home), "--batch", "--import", str(base / "pinned.asc")],
                check=True, capture_output=True, text=True,
            )
            payload = base / "message"
            payload.write_text("fixture signature input")
            signature = base / "message.asc"
            subprocess.run(
                ["gpg", "--homedir", str(extra_home), "--batch", "--pinentry-mode", "loopback",
                 "--passphrase", "", "--detach-sign", "--output", str(signature), str(payload)],
                check=True, capture_output=True, text=True,
            )
            accepted_by_mixed_keyring = subprocess.run(
                ["gpg", "--homedir", str(mixed_home), "--batch", "--verify", str(signature), str(payload)],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(accepted_by_mixed_keyring.returncode, 0)
            with self.assertRaisesRegex(ValueError, "expected exactly pinned primary key"):
                verify_keyring.verify(str(mixed_home), pinned_fpr)
            verify_keyring.verify(str(pinned_only_home), pinned_fpr)


class RPMFileConflictTests(unittest.TestCase):
    @staticmethod
    def file(path, mode, digest="", linkto="", user="u", group="g"):
        return file_conflicts.FileEntry(path, mode, digest, 8 if digest else 0, linkto, user, group)

    def test_shared_directories_allow_only_identical_metadata(self):
        dirs, identical = file_conflicts.check_conflicts((
            ("one", [self.file("/prefix", 0o40755, user="root")]),
            ("two", [self.file("/prefix", 0o40755, user="root")]),
        ))
        self.assertEqual((len(dirs), identical), (1, 0))

    def test_shared_directory_mode_owner_or_group_conflict_fails_closed(self):
        for second in (
            self.file("/prefix", 0o40700, user="root"),
            self.file("/prefix", 0o40755, user="builder"),
            self.file("/prefix", 0o40755, user="root", group="other"),
        ):
            with self.assertRaisesRegex(file_conflicts.ConflictError,
                                        "shared directory metadata conflict"):
                file_conflicts.check_conflicts((
                    ("one", [self.file("/prefix", 0o40755, user="root")]),
                    ("two", [second]),
                ))

    def test_single_package_directory_mode_variant_remains_valid(self):
        dirs, identical = file_conflicts.check_conflicts((
            ("isolated-source-variant", [self.file("/prefix/glibc", 0o40700, user="root")]),
        ))
        self.assertEqual((dirs, identical), ([], 0))

    def test_empty_transitional_package_has_valid_empty_file_roster(self):
        dirs, identical = file_conflicts.check_conflicts((("pyunbound-meta", []),))
        self.assertEqual((dirs, identical), ([], 0))

    def test_header_reader_uses_the_rpm_database_selected_by_the_workflow(self):
        tags = {
            1: "fixture", 2: "1", 3: "1", 4: ["/prefix/bin/fixture"],
            5: [0o100755], 6: ["abcd"], 7: [""], 8: ["root"], 9: ["root"], 10: 8,
        }
        macros = []

        class TransactionSet:
            def hdrFromFdno(self, fd):
                self.assert_fd = fd
                return tags

        fake_rpm = SimpleNamespace(
            RPMTAG_NAME=1, RPMTAG_VERSION=2, RPMTAG_RELEASE=3, RPMTAG_FILENAMES=4,
            RPMTAG_FILEMODES=5, RPMTAG_FILEDIGESTS=6, RPMTAG_FILELINKTOS=7,
            RPMTAG_FILEUSERNAME=8, RPMTAG_FILEGROUPNAME=9, RPMTAG_FILEDIGESTALGO=10,
            error=Exception, TransactionSet=TransactionSet,
            addMacro=lambda name, value: macros.append((name, value)),
        )
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / "fixture.rpm"
            path.write_bytes(b"test fixture")
            with (patch.dict(sys.modules, {"rpm": fake_rpm}),
                  patch.object(Path, "home", return_value=home)):
                package, entries = file_conflicts.read_rpm(path)
        self.assertIn("fixture-1-1", package)
        self.assertEqual(len(entries), 1)
        self.assertEqual(macros, [("_dbpath", str(home / "rpmdb"))])

    def test_header_reader_accepts_empty_transitional_package(self):
        tags = {1: "pyunbound", 2: "1.26.3", 3: "1", 4: [], 5: [], 6: [],
                7: [], 8: [], 9: [], 10: 8}
        class TransactionSet:
            def hdrFromFdno(self, fd): return tags
        fake_rpm = SimpleNamespace(
            RPMTAG_NAME=1, RPMTAG_VERSION=2, RPMTAG_RELEASE=3, RPMTAG_FILENAMES=4,
            RPMTAG_FILEMODES=5, RPMTAG_FILEDIGESTS=6, RPMTAG_FILELINKTOS=7,
            RPMTAG_FILEUSERNAME=8, RPMTAG_FILEGROUPNAME=9, RPMTAG_FILEDIGESTALGO=10,
            error=Exception, TransactionSet=TransactionSet, addMacro=lambda *_: None,
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pyunbound.rpm"
            path.write_bytes(b"fixture")
            with patch.dict(sys.modules, {"rpm": fake_rpm}):
                package, entries = file_conflicts.read_rpm(path)
        self.assertIn("pyunbound-1.26.3-1", package)
        self.assertEqual(entries, [])

    def test_identical_regular_file_is_allowed(self):
        left = self.file("/prefix/lib/shared.so", 0o100644, digest="abc")
        right = self.file("/prefix/lib/shared.so", 0o100644, digest="abc")
        self.assertEqual(file_conflicts.check_conflicts((("one", [left]), ("two", [right]))), ([], 1))

    def test_different_regular_file_payload_is_rejected(self):
        left = self.file("/prefix/bin/tool", 0o100755, digest="abc")
        right = self.file("/prefix/bin/tool", 0o100755, digest="def")
        with self.assertRaisesRegex(file_conflicts.ConflictError, "non-identical file collision"):
            file_conflicts.check_conflicts((("one", [left]), ("two", [right])))

    def test_directory_file_type_mismatch_is_rejected(self):
        directory = self.file("/prefix/lib", 0o40755)
        regular = self.file("/prefix/lib", 0o100644, digest="abc")
        with self.assertRaisesRegex(file_conflicts.ConflictError, "path type collision"):
            file_conflicts.check_conflicts((("one", [directory]), ("two", [regular])))

    def test_different_symlink_payload_is_rejected(self):
        left = self.file("/prefix/bin/pkg", 0o120777, linkto="tool-a")
        right = self.file("/prefix/bin/pkg", 0o120777, linkto="tool-b")
        with self.assertRaisesRegex(file_conflicts.ConflictError, "non-identical file collision"):
            file_conflicts.check_conflicts((("one", [left]), ("two", [right])))


if __name__ == "__main__":
    unittest.main()
