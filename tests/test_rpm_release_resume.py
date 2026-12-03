import hashlib
import importlib.util
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from argparse import Namespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


resume = load_script("resume_rpm_release_assets", "resume-rpm-release-assets.py")
publisher = load_script("publish_rpm_release_assets", "publish-rpm-release-assets.py")
sync = load_script("prepare_rpm_sync", "prepare-rpm-sync.py")
fetch_assets = load_script("fetch_rpm_release_assets", "fetch-rpm-release-assets.py")


REPOSITORY = "Leonisaurov/dnf-for-termux"
REVISION = "a" * 64


def package(index: int) -> dict[str, str]:
    return {
        "Package": f"package-{index}",
        "Version": "1.0",
        "Architecture": "aarch64",
        "SHA256": hashlib.sha256(f"source-{index}".encode()).hexdigest(),
    }


def release_asset(item: dict[str, str], revision: str = REVISION, digest: str | None = None):
    filename = resume.asset_filename(item, revision)
    return {
        "name": filename,
        "url": f"https://github.com/{REPOSITORY}/releases/download/run-1/{filename}",
        "digest": "sha256:" + (digest or hashlib.sha256(filename.encode()).hexdigest()),
    }


class ResumePlanTests(unittest.TestCase):
    def test_resumes_2495_of_3040_packages(self):
        selection = [package(index) for index in range(3040)]
        assets = [release_asset(item) for item in selection[:2495]]

        missing, reusable = resume.make_plan(selection, assets, REPOSITORY, REVISION)

        self.assertEqual(2495, len(reusable))
        self.assertEqual(545, len(missing))
        self.assertEqual(selection[2495:], missing)
        self.assertEqual(
            set(reusable),
            {item["Package"] for item in selection[:2495]},
        )

    def test_rejects_wrong_source_revision_digest_and_url(self):
        item = package(1)
        wrong_source = dict(item, SHA256=hashlib.sha256(b"other").hexdigest())
        wrong_revision = release_asset(item, revision="b" * 64)
        wrong_digest = dict(release_asset(item), digest="sha256:invalid")
        wrong_host = dict(
            release_asset(item),
            url=release_asset(item)["url"].replace("github.com", "example.com"),
        )

        missing, reusable = resume.make_plan(
            [item],
            [
                release_asset(wrong_source),
                wrong_revision,
                wrong_digest,
                wrong_host,
            ],
            REPOSITORY,
            REVISION,
        )

        self.assertEqual([item], missing)
        self.assertEqual({}, reusable)

    def test_partial_retry_resumes_only_the_remaining_assets(self):
        selection = [package(index) for index in range(3)]
        first_run_assets = [release_asset(selection[0])]
        missing, reused = resume.make_plan(selection, first_run_assets, REPOSITORY, REVISION)
        self.assertEqual(selection[1:], missing)
        self.assertEqual({selection[0]["Package"]}, set(reused))

        after_another_partial_upload = first_run_assets + [release_asset(selection[1])]
        missing, reused = resume.make_plan(
            selection, after_another_partial_upload, REPOSITORY, REVISION
        )
        self.assertEqual([selection[2]], missing)
        self.assertEqual(
            {selection[0]["Package"], selection[1]["Package"]}, set(reused)
        )

    def test_duplicate_packages_fail_closed(self):
        item = package(1)
        with self.assertRaises(resume.ResumeError):
            resume.make_plan([item, item], [], REPOSITORY, REVISION)


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.selection = [package(1), package(2)]
        self.reused_package, self.new_package = self.selection
        self.reused = release_asset(self.reused_package)
        self.reused_metadata = {
            "asset_url": self.reused["url"],
            "rpm_sha256": self.reused["digest"][7:],
            "rpm_filename": self.reused["name"],
        }
        self.selection_path = self.root / "selection.json"
        self.selection_path.write_text(json.dumps(self.selection))
        self.existing_path = self.root / "existing.json"
        self.existing_path.write_text(
            json.dumps({"by_package": {self.reused_package["Package"]: self.reused_metadata}})
        )
        self.rpm_dir = self.root / "rpms"
        self.rpm_dir.mkdir()
        (self.rpm_dir / "pending.rpm").write_bytes(b"converted and signed rpm")

    def tearDown(self):
        self.temp.cleanup()

    def args(self, *, dry_run=False):
        return Namespace(
            repository=REPOSITORY,
            selection=str(self.selection_path),
            rpm_dir=str(self.rpm_dir),
            asset_dir=str(self.root / "assets"),
            revision=REVISION,
            run_id="12345",
            run_attempt="1",
            commit="deadbeef",
            output=str(self.root / "asset-urls.json"),
            existing_assets=str(self.existing_path),
            dry_run=dry_run,
        )

    def test_uploads_only_missing_rpm_and_writes_complete_mapping(self):
        calls = []
        with (
            patch.object(publisher, "query_name", return_value=self.new_package["Package"]),
            patch.object(publisher, "gh", side_effect=lambda args: calls.append(args)),
        ):
            publisher.upload(self.args())

        self.assertEqual(2, len(calls))
        self.assertIn("-f", calls[0])
        self.assertIn("make_latest=false", calls[0])
        self.assertEqual(1, calls[1].index("--repo") - 3)
        result = json.loads((self.root / "asset-urls.json").read_text())
        self.assertEqual(
            {item["Package"] for item in self.selection}, set(result["by_package"])
        )
        self.assertEqual(self.reused_metadata, result["by_package"][self.reused_package["Package"]])
        new_asset = result["by_package"][self.new_package["Package"]]
        self.assertIn("dnf5-aarch64-12345-1-001", new_asset["asset_url"])
        self.assertIn(new_asset["rpm_sha256"], result["by_checksum"])

    def test_dry_run_builds_the_full_mapping_without_github_writes(self):
        calls = []
        with (
            patch.object(publisher, "query_name", return_value=self.new_package["Package"]),
            patch.object(publisher, "gh", side_effect=lambda args: calls.append(args)),
        ):
            publisher.upload(self.args(dry_run=True))

        self.assertEqual([], calls)
        result = json.loads((self.root / "asset-urls.json").read_text())
        self.assertEqual(2, len(result["by_package"]))

    def test_finish_merges_reused_and_new_assets_into_catalog(self):
        missing_asset = release_asset(self.new_package)
        assets_path = self.root / "asset-urls.json"
        assets_path.write_text(
            json.dumps(
                {
                    "by_package": {
                        self.reused_package["Package"]: self.reused_metadata,
                        self.new_package["Package"]: {
                            "asset_url": missing_asset["url"],
                            "rpm_sha256": missing_asset["digest"][7:],
                            "rpm_filename": missing_asset["name"],
                        },
                    }
                }
            )
        )
        current_path = self.root / "current-catalog.json"
        current_path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "converter_revision": REVISION,
                    "packages": {
                        item["Package"]: {
                            "source_sha256": item["SHA256"],
                            "version": item["Version"],
                            "asset_url": "",
                            "rpm_sha256": "",
                            "rpm_filename": "",
                        }
                        for item in self.selection
                    },
                }
            )
        )
        project_dir = self.root / "project-rpms"
        project_dir.mkdir()
        (project_dir / "project.rpm").write_bytes(b"project rpm")
        output_path = self.root / "catalog.json"
        args = Namespace(
            current_catalog=str(current_path),
            asset_urls=str(assets_path),
            project_rpms=str(project_dir),
            output=str(output_path),
        )

        with (
            patch.object(sync, "package_name", return_value="project-package"),
            patch.object(sync, "sha256", return_value="f" * 64),
        ):
            sync.finish(args)

        catalog = json.loads(output_path.read_text())
        self.assertEqual(2, len(catalog["packages"]))
        self.assertEqual(
            self.reused_metadata["asset_url"],
            catalog["packages"][self.reused_package["Package"]]["asset_url"],
        )
        self.assertEqual(
            missing_asset["url"],
            catalog["packages"][self.new_package["Package"]]["asset_url"],
        )
        self.assertIn("project-package", catalog["project_packages"])


class FetchReleaseAssetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "full"
        self.output.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def make_asset_package(self, item: dict[str, str], content: bytes):
        filename = resume.asset_filename(item, REVISION)
        return {
            "source_sha256": item["SHA256"],
            "version": item["Version"],
            "asset_url": f"https://github.com/{REPOSITORY}/releases/download/run/{filename}",
            "rpm_sha256": hashlib.sha256(content).hexdigest(),
            "rpm_filename": filename,
        }

    def make_previous_repo(self, checksum: str):
        repodata = self.root / "previous" / "repodata"
        repodata.mkdir(parents=True)
        opened = ET.tostring(
            ET.Element("metadata", {"packages": "1"}), encoding="utf-8", xml_declaration=True
        )
        root = ET.fromstring(opened)
        package_node = ET.SubElement(root, "package")
        ET.SubElement(package_node, "checksum").text = checksum
        opened = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        compressed = gzip.compress(opened, mtime=0)
        (repodata / "primary.xml.gz").write_bytes(compressed)
        repomd = ET.Element("repomd")
        data = ET.SubElement(repomd, "data", {"type": "primary"})
        ET.SubElement(data, "checksum").text = hashlib.sha256(compressed).hexdigest()
        ET.SubElement(data, "open-checksum").text = hashlib.sha256(opened).hexdigest()
        ET.SubElement(data, "location", {"href": "repodata/primary.xml.gz"})
        repomd_path = repodata / "repomd.xml"
        repomd_path.write_bytes(ET.tostring(repomd, encoding="utf-8", xml_declaration=True))
        return repomd_path

    def test_downloads_only_assets_not_preserved_by_previous_repodata(self):
        old_package = package(1)
        new_package = package(2)
        old_content = b"old rpm"
        new_content = b"new rpm"
        old_metadata = self.make_asset_package(old_package, old_content)
        new_metadata = self.make_asset_package(new_package, new_content)
        previous_catalog = self.root / "previous-catalog.json"
        previous_catalog.write_text(
            json.dumps(
                {
                    "converter_revision": REVISION,
                    "packages": {old_package["Package"]: old_metadata},
                }
            )
        )
        current_catalog = self.root / "current-catalog.json"
        current_catalog.write_text(
            json.dumps(
                {
                    "converter_revision": REVISION,
                    "packages": {
                        old_package["Package"]: old_metadata,
                        new_package["Package"]: new_metadata,
                    },
                }
            )
        )
        repomd_path = self.make_previous_repo(old_metadata["rpm_sha256"])
        args = Namespace(
            current_catalog=str(current_catalog),
            previous_catalog=str(previous_catalog),
            previous_repomd=str(repomd_path),
            repository=REPOSITORY,
            output=str(self.output),
            jobs=2,
        )
        calls = []

        def fake_curl(command, **kwargs):
            calls.append(command[-1])
            output = Path(command[command.index("--output") + 1])
            output.write_bytes(new_content)
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(fetch_assets.subprocess, "run", side_effect=fake_curl):
            fetch_assets.fetch(args)

        self.assertEqual([new_metadata["asset_url"]], calls)
        self.assertEqual(new_content, (self.output / new_metadata["rpm_filename"]).read_bytes())
        self.assertFalse((self.output / old_metadata["rpm_filename"]).exists())

    def test_converter_revision_change_invalidates_previous_metadata_checkpoint(self):
        package_data = package(1)
        checksum = hashlib.sha256(b"rpm").hexdigest()
        current = {
            "converter_revision": REVISION,
            "packages": {
                package_data["Package"]: {
                    "source_sha256": package_data["SHA256"],
                    "rpm_sha256": checksum,
                }
            },
        }
        previous = {
            "converter_revision": "b" * 64,
            "packages": {
                package_data["Package"]: {
                    "source_sha256": package_data["SHA256"],
                    "rpm_sha256": checksum,
                }
            },
        }

        kept = fetch_assets.preserved_checksums(
            current, previous, {checksum}
        )

        self.assertEqual(set(), kept)

    def test_unset_tmpdir_does_not_break_mkrepo_before_input_validation(self):
        empty_repo = self.root / "empty-repo"
        empty_repo.mkdir()
        environment = os.environ.copy()
        environment.pop("TMPDIR", None)

        result = subprocess.run(
            ["bash", str(ROOT / "scripts" / "mkrepo.sh"), str(empty_repo)],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )

        self.assertEqual(1, result.returncode)
        self.assertIn("no hay .rpm", result.stderr)
        self.assertNotIn("TMPDIR: unbound variable", result.stderr)


if __name__ == "__main__":
    unittest.main()
