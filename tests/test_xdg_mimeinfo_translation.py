from __future__ import annotations

import importlib.machinery
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONVERTER = importlib.machinery.SourceFileLoader(
    "termux_apt_to_rpm_xdg_mimeinfo_test",
    str(ROOT / "scripts" / "termux-apt-to-rpm.py"),
).load_module()
BUNDLE = importlib.machinery.SourceFileLoader(
    "perl_file_mimeinfo_bundle_test",
    str(ROOT / "scripts" / "build-perl-file-mimeinfo-bundle.py"),
).load_module()


class XdgMimeInfoTranslationTests(unittest.TestCase):
    def scriptlet(self, package: str, filename: str, body: str):
        temporary = tempfile.TemporaryDirectory()
        control = Path(temporary.name)
        (control / filename).write_text(
            "#!/data/data/com.termux/files/usr/bin/sh\n" + body
        )
        return temporary, control

    def test_xdg_utils_translates_cpan_install_to_offline_module_check(self):
        temporary, control = self.scriptlet(
            "xdg-utils", "postinst",
            "echo 'Sideloading Perl File::MimeInfo ...'\n"
            "cpan -Ti File::MimeInfo\nexit 0\n",
        )
        with temporary:
            interpreter, body = CONVERTER.scriptlet_parts("xdg-utils", control, "postinst")
        self.assertEqual(interpreter, "/system/bin/sh")
        self.assertIn(
            '"/data/data/com.termux/files/usr/bin/perl" -MFile::MimeInfo -e "exit 0"',
            body,
        )
        self.assertNotIn("cpan -Ti", body)

    def test_changed_xdg_utils_cpan_command_fails_closed(self):
        temporary, control = self.scriptlet(
            "xdg-utils", "postinst", "cpan -T -i File::MimeInfo\n"
        )
        with temporary, self.assertRaises(CONVERTER.ConversionError):
            CONVERTER.scriptlet_parts("xdg-utils", control, "postinst")

    def test_only_xdg_utils_receives_the_explicit_bundle_requirement(self):
        self.assertEqual(
            CONVERTER.supplemental_rpm_requirements("xdg-utils"),
            ["perl-file-mimeinfo-bundle = 0.37-1"],
        )
        self.assertEqual(CONVERTER.supplemental_rpm_requirements("supertux"), [])

    def test_bundle_source_manifest_is_https_pinned_and_perl_licensed(self):
        config = BUNDLE.read_config(ROOT / "config/perl-file-mimeinfo-bundle.json")
        self.assertEqual(len(config["sources"]), 7)
        self.assertEqual(config["requires"], ["perl >= 5.44.0"])
        self.assertEqual(config["termux_perl_version"], "5.44.0")
        self.assertTrue(all(source["url"].startswith("https://cpan.metacpan.org/")
                            for source in config["sources"]))
        self.assertTrue(all(source["license"] == "perl_5" for source in config["sources"]))

    def test_bundle_source_pin_rejects_untrusted_host_and_invalid_hash(self):
        config = json.loads((ROOT / "config/perl-file-mimeinfo-bundle.json").read_text())
        config["sources"][0]["url"] = config["sources"][0]["url"].replace(
            "cpan.metacpan.org", "example.invalid"
        )
        with tempfile.TemporaryDirectory() as temporary:
            bad_url = Path(temporary) / "bad-url.json"
            bad_url.write_text(json.dumps(config))
            with self.assertRaises(SystemExit):
                BUNDLE.read_config(bad_url)
        config = json.loads((ROOT / "config/perl-file-mimeinfo-bundle.json").read_text())
        config["sources"][0]["sha256"] = "not-a-sha256"
        with tempfile.TemporaryDirectory() as temporary:
            bad_hash = Path(temporary) / "bad-hash.json"
            bad_hash.write_text(json.dumps(config))
            with self.assertRaises(SystemExit):
                BUNDLE.read_config(bad_hash)


if __name__ == "__main__":
    unittest.main()
