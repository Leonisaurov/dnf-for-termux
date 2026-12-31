import importlib.machinery
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
AUDIT = importlib.machinery.SourceFileLoader(
    "dpkg_maintainer_audit_test", str(ROOT / "scripts/audit-deb-maintainer-compat.py")
).load_module()


class DpkgMaintainerAuditTests(unittest.TestCase):
    def test_detects_requested_helper_families_and_declared_trigger_text(self):
        text = """#!/data/data/com.termux/files/usr/bin/sh
dpkg-query -W package
dpkg -L package
dpkg --compare-versions 1 lt 2
dpkg-trigger --no-await package
update-alternatives --install /usr/bin/a a /usr/bin/a 10
py3compile -p package
py3clean -p package
ldconfig
update-mime-database /share/mime
update-desktop-database /share/applications
gtk-update-icon-cache -f /share/icons
gtk-query-immodules-3.0
glib-compile-schemas /share/glib-2.0/schemas
gdk-pixbuf-query-loaders
dpkg-divert --add /usr/bin/example
dpkg-maintscript-helper rm_conffile /etc/example
db_get package/question
ucf /source /target
cpan -Ti File::MimeInfo
pip --version
"""
        found = {item["command"]: item for item in AUDIT.findings_in(text)}
        self.assertEqual(set(found), set(AUDIT.COMMANDS))
        self.assertEqual(found["dpkg-divert"]["classification"], "unsupported-fail-closed")
        self.assertEqual(found["update-alternatives"]["classification"], "scoped-source-bound-provider")
        self.assertEqual(found["cpan"]["classification"], "scoped-source-rewrite")

    def test_ignores_command_names_embedded_in_path_or_longer_identifier(self):
        text = "/data/data/com.termux/files/usr/share/doc/update-mime-database/readme\n"
        text += "not-update-alternatives extra\n"
        text += "echo /data/data/com.termux/files/usr/bin/dpkg-query is an example\n"
        text += "# /data/data/com.termux/files/usr/bin/py3compile -p documentation-only\n"
        text += "message='\u0024PREFIX/bin/update-alternatives --install example'\n"
        self.assertEqual(AUDIT.findings_in(text), [])

    def test_detects_absolute_prefix_and_wrapped_executable_positions(self):
        text = "/data/data/com.termux/files/usr/bin/dpkg-query -W package\n"
        text += '"$PREFIX/bin/py3compile" -p package\n'
        text += "if ! env FOO=bar /usr/bin/dpkg -L package; then exit 1; fi\n"
        text += "command db_get example/question\n"
        found = {item["command"] for item in AUDIT.findings_in(text)}
        self.assertEqual(found, {"dpkg-query", "py3compile", "dpkg -L", "debconf"})

    def test_audits_exact_manifest_bound_deb_and_declarative_triggers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package_root = root / "deb-root"
            control = package_root / "DEBIAN"
            control.mkdir(parents=True)
            control.chmod(0o755)
            (control / "control").write_text(
                "Package: fixture-audit\nVersion: 1.0-1\nArchitecture: all\n"
                "Maintainer: fixture <fixture@example.invalid>\nDescription: audit fixture\n"
            )
            postinst = control / "postinst"
            postinst.write_text("#!/bin/sh\nupdate-mime-database /share/mime\n")
            postinst.chmod(0o755)
            (control / "triggers").write_text("interest /share/mime\n")
            deb = root / "fixture.deb"
            subprocess.run(["dpkg-deb", "--build", str(package_root), str(deb)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            work = root / "work"
            deb_dir = work / "convert" / "termux-x11" / "debs"
            deb_dir.mkdir(parents=True)
            copied = deb_dir / deb.name
            copied.write_bytes(deb.read_bytes())
            digest = hashlib.sha256(copied.read_bytes()).hexdigest()
            manifest = {
                "schema": 1, "arch": "x86_64", "package_count": 1,
                "verified_sources": {"termux-x11": {
                    "key_fingerprint": "fixture", "inrelease_sha256": "a" * 64,
                    "index_sha256": "b" * 64,
                }},
                "packages": [{"source": "termux-x11", "name": "fixture-audit", "version": "1.0-1",
                              "architecture": "all", "deb_sha256": digest}],
            }
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            expected_manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            report = AUDIT.run(SimpleNamespace(manifest=manifest_path, work=work))
        self.assertEqual(report["manifest_package_count"], 1)
        self.assertEqual(report["manifest_sha256"], expected_manifest_sha)
        self.assertEqual(report["command_occurrences"]["update-mime-database"]["classification"],
                         "native-command-runtime-gated")
        self.assertEqual(report["packages"][0]["scripts"][1]["declared_triggers"], ["interest /share/mime"])

    def test_rejects_missing_or_changed_source_deb(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps({
                "schema": 1, "arch": "x86_64", "package_count": 1,
                "verified_sources": {"termux-main": {
                    "key_fingerprint": "fixture", "inrelease_sha256": "a" * 64,
                    "index_sha256": "b" * 64,
                }},
                "packages": [{"source": "termux-main", "name": "fixture", "version": "1",
                               "architecture": "all", "deb_sha256": "c" * 64}],
            }))
            with self.assertRaisesRegex(ValueError, "missing or changed source DEB"):
                AUDIT.run(SimpleNamespace(manifest=manifest_path, work=root / "empty-work"))

    def test_rejects_source_row_without_verified_index_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps({
                "schema": 1, "arch": "x86_64", "package_count": 0,
                "verified_sources": {"termux-main": {"key_fingerprint": "fixture"}},
                "packages": [],
            }))
            with self.assertRaisesRegex(ValueError, "lacks inrelease_sha256"):
                AUDIT.run(SimpleNamespace(manifest=manifest_path, work=root / "empty-work"))


if __name__ == "__main__":
    unittest.main()
