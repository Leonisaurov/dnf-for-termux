import gzip
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import urllib.parse
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetch_state = load_module("fetch_rpm_repo_state", "scripts/fetch-rpm-repo-state.py")
resolve_stack = load_module("resolve_project_stack", "scripts/resolve-project-stack.py")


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

    def test_malformed_repomd_fails_closed(self):
        args = SimpleNamespace(baseurl="https://repo.example.test", output="unused")
        with tempfile.TemporaryDirectory() as temp, patch.object(
            fetch_state, "download", lambda url, target: target.write_text("<repomd>")
        ), patch.object(fetch_state.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr="", stdout="")):
            args.output = str(Path(temp) / "repo")
            with self.assertRaises(ET.ParseError):
                fetch_state.fetch(args)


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


if __name__ == "__main__":
    unittest.main()
