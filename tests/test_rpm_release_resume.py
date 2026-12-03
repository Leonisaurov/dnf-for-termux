import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
