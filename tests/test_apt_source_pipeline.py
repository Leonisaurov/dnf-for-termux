import hashlib
import importlib.util
import json
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "resume_apt_source_pipeline", ROOT / "scripts/resume-apt-source-pipeline.py"
)
PIPELINE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PIPELINE)


class ResumablePipelineTests(unittest.TestCase):
    def test_catalog_continuation_rolls_forward_reattested_snapshot_and_imports_prior_public_key(self):
        workflow = (ROOT / ".github/workflows/dnf-arm64-catalog-continuation.yml").read_text()
        stage = workflow.split("Execute three bounded current ARM64 jobs with failure ledgers", 1)[1]
        stage = stage.split("- name:", 1)[0]
        self.assertIn("--checkpoint \"$RUNNER_TEMP/reattested-checkpoint.json\" \\", stage)
        self.assertIn("--roll-forward \\", stage)
        signing = workflow.split("Sign staged output with an ephemeral key and verify source repos", 1)[1]
        self.assertIn('rpm --import "$PRIOR_ROOT/continuation-public.gpg"', signing)
        self.assertIn('rpm --dbpath "$rpm_db" --import "$PRIOR_ROOT/continuation-public.gpg"', signing)
        self.assertIn('rpm --dbpath "$signing_db" -K "$rpm_file"', signing)
        self.assertIn('rpm --dbpath "$rpm_db" -K "$rpm_file"', signing)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "sources.json"
        self.plan = self.root / "plan.json"
        self.work = self.root / "work"
        self.out = self.root / "out"
        self.checkpoint = self.root / "checkpoint.json"
        self.source = {
            "abi": "bionic", "priority": 100, "trust": "official", "base_url": "https://fixture.invalid",
            "distribution": "stable", "component": "main",
            "architectures": ["aarch64"], "allowed_dependencies": ["main"],
        }
        self.config.write_text(json.dumps({
            "source_registry": "fixture@abc", "sources": {"main": self.source}
        }))
        self.plan.write_text(json.dumps({
            "source_registry": "fixture@abc", "arch": "aarch64", "source_ids": ["main"],
            "limits": {"packages": 2, "deb_bytes": 1000},
            "batches": [
                {"id": "one", "packages": [{"source": "main", "name": "first"}]},
                {"id": "two", "packages": [{"source": "main", "name": "second"}]},
            ],
        }))
        self.records = {
            "first": self.package("first", "1.0-1", b"first deb"),
            "second": self.package("second", "2.0-1", b"second deb"),
        }
        self.index_sha = "a" * 64
        self.convert_calls = []

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def package(name, version, payload):
        return {
            "Package": name, "Version": version, "Architecture": "aarch64",
            "Filename": f"pool/{name}.deb", "Size": len(payload),
            "SHA256": hashlib.sha256(payload).hexdigest(), "_payload": payload,
        }

    def sources(self, _source_id, _source, _arch, _config_dir):
        records = [{k: v for k, v in row.items() if k != "_payload"}
                   for row in self.records.values()]
        return records, {
            "key_fingerprint": "F" * 40, "inrelease_sha256": "b" * 64,
            "index_sha256": self.index_sha,
        }

    def latest(self, records, name, _arch):
        return next(row for row in records if row["Package"] == name)

    def resolve(self, _source_id, seed, _indexes, _sources, _arch):
        return [("main", seed)]

    def fetch(self, url):
        name = Path(url).name.removesuffix(".deb")
        return self.records[name]["_payload"]

    def write_rpm(self, package, _deb, rpm_dir, _work, _arch):
        self.convert_calls.append(package["Package"])
        version, release = package["Version"].rsplit("-", 1)
        result = rpm_dir / f"{package['Package']}-{version}-{release}.aarch64.rpm"
        result.write_bytes(("rpm:" + package["Package"]).encode())
        return result

    def execute_batch(self, batch, roll_forward=False):
        with (patch.object(PIPELINE.CANARY, "source_packages", self.sources),
              patch.object(PIPELINE.CANARY, "latest_package", self.latest),
              patch.object(PIPELINE.CANARY, "resolve_dependency_closure", self.resolve),
              patch.object(PIPELINE.CANARY, "validate_selection_consistency"),
              patch.object(PIPELINE.CANARY, "source_conflicts", return_value=[]),
              patch.object(PIPELINE.CANARY, "fetch", self.fetch),
              patch.object(PIPELINE.APT, "write_rpm", self.write_rpm)):
            return PIPELINE.run_batch(
                self.config, self.plan, batch, "aarch64", self.work, self.out,
                self.checkpoint, roll_forward
            )

    def test_incremental_batches_resume_without_reconversion(self):
        first = self.execute_batch("one")
        self.assertEqual((first["converted"], first["resumed"], first["verified_sources"]), (1, 0, 1))
        first_rpm = next((self.out / "main").glob("*.rpm"))
        original = first_rpm.read_bytes()
        retry = self.execute_batch("one")
        self.assertEqual((retry["converted"], retry["resumed"]), (0, 1))
        self.assertEqual(first_rpm.read_bytes(), original)
        second = self.execute_batch("two")
        self.assertEqual((second["converted"], second["resumed"]), (1, 0))
        checkpoint = json.loads(self.checkpoint.read_text())
        self.assertEqual(set(checkpoint["batches"]), {"one", "two"})
        self.assertEqual(len(checkpoint["packages"]), 2)
        manifest = json.loads((self.out / "source-manifest.json").read_text())
        self.assertEqual(manifest["package_count"], 2)
        self.assertEqual([row["name"] for row in manifest["packages"]], ["first", "second"])
        self.assertEqual(self.convert_calls, ["first", "second"])

    def test_changed_signed_snapshot_rejects_checkpoint(self):
        self.execute_batch("one")
        self.index_sha = "c" * 64
        with self.assertRaisesRegex(PIPELINE.PipelineError, "use --roll-forward"):
            self.execute_batch("two")
        forwarded = self.execute_batch("one", roll_forward=True)
        self.assertEqual((forwarded["converted"], forwarded["resumed"]), (1, 0))
        checkpoint = json.loads(self.checkpoint.read_text())
        self.assertEqual(checkpoint["generation"], 1)

    def test_unrelated_verified_checkpoint_package_does_not_block_independent_batch(self):
        first = self.execute_batch("one")
        self.assertEqual(first["converted"], 1)
        second = self.execute_batch("two")
        self.assertEqual((second["converted"], second["prerequisites"]), (1, 0))
        manifest = json.loads((self.out / "source-manifest.json").read_text())
        self.assertEqual({row["name"] for row in manifest["packages"]}, {"first", "second"})

    def test_declared_required_prerequisite_missing_from_resolved_closure_fails_closed(self):
        plan = json.loads(self.plan.read_text())
        plan["batches"][1]["prerequisites"] = [{
            "source": "main", "name": "first", "version": "1.0-1", "architecture": "aarch64"
        }]
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(PIPELINE.PipelineError, "batch prerequisite is not an exact checkpoint package"):
            self.execute_batch("two")

    def test_signed_stage_mutation_is_replaced_from_valid_unsigned_cache(self):
        self.execute_batch("one")
        rpm = next((self.out / "main").glob("*.rpm"))
        rpm.write_bytes(rpm.read_bytes() + b"signature mutation")
        result = self.execute_batch("one")
        self.assertEqual((result["converted"], result["resumed"]), (0, 1))
        self.assertEqual(self.convert_calls, ["first"])
        self.assertEqual(rpm.read_bytes(), b"rpm:first")

    def test_dependency_prerequisite_requires_exact_snapshot_and_verified_cache(self):
        plan = json.loads(self.plan.read_text())
        plan["batches"][1]["prerequisites"] = [{
            "source": "main", "name": "first", "version": "1.0-1", "architecture": "aarch64"
        }]
        self.plan.write_text(json.dumps(plan))
        real_resolve = self.resolve

        def resolve(source_id, seed, indexes, sources, arch):
            if seed["Package"] == "second":
                return [("main", self.records["first"]), ("main", seed)]
            return real_resolve(source_id, seed, indexes, sources, arch)

        with patch.object(self, "resolve", resolve):
            first = self.execute_batch("one")
            second = self.execute_batch("two")
        self.assertEqual(first["converted"], 1)
        self.assertEqual((second["converted"], second["prerequisites"]), (1, 1))
        self.assertTrue(any((self.out / "main").glob("first-*.aarch64.rpm")))

        checkpoint = json.loads(self.checkpoint.read_text())
        row = next(row for row in checkpoint["packages"].values() if row["name"] == "first")
        cache = self.work / "rpm-cache" / "main" / row["rpm_filename"]
        cache.write_bytes(b"corrupted")
        with patch.object(self, "resolve", resolve):
            with self.assertRaisesRegex(PIPELINE.PipelineError, "verified unsigned RPM cache"):
                self.execute_batch("two")

    def test_dependency_prerequisite_transfers_to_fresh_workdir(self):
        plan = json.loads(self.plan.read_text())
        plan["batches"][1]["prerequisites"] = [{
            "source": "main", "name": "first", "version": "1.0-1", "architecture": "aarch64"
        }]
        self.plan.write_text(json.dumps(plan))
        real_resolve = self.resolve

        def resolve(source_id, seed, indexes, sources, arch):
            if seed["Package"] == "second":
                return [("main", self.records["first"]), ("main", seed)]
            return real_resolve(source_id, seed, indexes, sources, arch)

        with patch.object(self, "resolve", resolve):
            first = self.execute_batch("one")
        self.assertEqual(first["converted"], 1)
        first_checkpoint = json.loads(self.checkpoint.read_text())

        fresh_work = self.root / "fresh-work"
        fresh_out = self.root / "fresh-out"
        fresh_checkpoint = self.root / "fresh-checkpoint.json"
        fresh_work.mkdir()
        (fresh_work / "rpm-cache").mkdir()
        shutil.copytree(self.work / "rpm-cache", fresh_work / "rpm-cache", dirs_exist_ok=True)
        fresh_checkpoint.write_text(json.dumps(first_checkpoint))
        with (patch.object(PIPELINE.CANARY, "source_packages", self.sources),
              patch.object(PIPELINE.CANARY, "latest_package", self.latest),
              patch.object(PIPELINE.CANARY, "resolve_dependency_closure", resolve),
              patch.object(PIPELINE.CANARY, "validate_selection_consistency"),
              patch.object(PIPELINE.CANARY, "source_conflicts", return_value=[]),
              patch.object(PIPELINE.CANARY, "fetch", self.fetch),
              patch.object(PIPELINE.APT, "write_rpm", self.write_rpm)):
            second = PIPELINE.run_batch(
                self.config, self.plan, "two", "aarch64", fresh_work, fresh_out,
                fresh_checkpoint,
            )
        self.assertEqual((second["converted"], second["prerequisites"]), (1, 1))
        self.assertTrue(any((fresh_out / "main").glob("first-*.aarch64.rpm")))
        manifest = json.loads((fresh_out / "source-manifest.json").read_text())
        self.assertEqual(manifest["package_count"], 2)
        self.assertEqual({row["name"] for row in manifest["packages"]}, {"first", "second"})

    def test_large_singleton_requires_explicit_plan_cap(self):
        large_payload = b"large but bounded package"
        self.records["first"] = self.package("first", "1.0-1", large_payload)
        plan = json.loads(self.plan.read_text())
        plan["limits"] = {"packages": 2, "deb_bytes": 4,
                          "single_package_bytes": 32, "job_deb_bytes": 64}
        self.plan.write_text(json.dumps(plan))
        result = self.execute_batch("one")
        self.assertEqual(result["converted"], 1)
        self.assertEqual(result["deb_download_bytes"], len(large_payload))

        self.checkpoint.unlink()
        self.convert_calls.clear()
        plan["limits"]["single_package_bytes"] = len(large_payload) - 1
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(PIPELINE.PipelineError, "hard singleton cap"):
            self.execute_batch("one")
        self.assertEqual(self.convert_calls, [])

    def test_signed_deb_hash_mismatch_fails_before_conversion(self):
        with (patch.object(PIPELINE.CANARY, "source_packages", self.sources),
              patch.object(PIPELINE.CANARY, "latest_package", self.latest),
              patch.object(PIPELINE.CANARY, "resolve_dependency_closure", self.resolve),
              patch.object(PIPELINE.CANARY, "validate_selection_consistency"),
              patch.object(PIPELINE.CANARY, "source_conflicts", return_value=[]),
              patch.object(PIPELINE.CANARY, "fetch", return_value=b"tampered"),
              patch.object(PIPELINE.APT, "write_rpm", self.write_rpm)):
            with self.assertRaisesRegex(PIPELINE.PipelineError, "DEB digest differs"):
                PIPELINE.run_batch(self.config, self.plan, "one", "aarch64",
                                   self.work, self.out, self.checkpoint)
        self.assertEqual(self.convert_calls, [])

    def test_global_schedule_exact_identity_is_consumed(self):
        package = self.records["first"]
        converter = {
            "apt_converter": PIPELINE.sha256(ROOT / "scripts/termux-apt-to-rpm.py"),
            "source_verifier": PIPELINE.sha256(ROOT / "scripts/termux-apt-source-canary.py"),
            "pipeline": PIPELINE.sha256(ROOT / "scripts/resume-apt-source-pipeline.py"),
            "bootstrap_target_policy": PIPELINE.sha256(PIPELINE.APT.BOOTSTRAP_TARGET_POLICY),
            "bootstrap_directory_roster": PIPELINE.sha256(PIPELINE.APT.BOOTSTRAP_OWNED_DIRECTORIES),
            "coinstall_directory_policy": PIPELINE.APT.coinstall_directory_policy_identity("aarch64"),
            "target_arch": "aarch64",
        }
        identity = {"source": "main", "name": package["Package"],
                    "version": package["Version"], "architecture": package["Architecture"],
                    "sha256": package["SHA256"], "deb_size": package["Size"],
                    "converter_sha256": PIPELINE.canonical_hash(converter)}
        request = {"source": "main", "name": "first", "version": package["Version"],
                   "architecture": package["Architecture"], "sha256": package["SHA256"],
                   "conversion_key": PIPELINE.canonical_hash(identity)}
        plan = json.loads(self.plan.read_text())
        plan["batches"][0]["packages"] = [request]
        self.plan.write_text(json.dumps(plan))
        result = self.execute_batch("one")
        self.assertEqual((result["converted"], result["package_count"]), (1, 1))

    def test_duplicate_requests_and_batch_cap_fail_closed(self):
        plan = json.loads(self.plan.read_text())
        plan["batches"][0]["packages"].append({"source": "main", "name": "first"})
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(PIPELINE.PipelineError, "duplicate package requests"):
            self.execute_batch("one")
        plan["batches"][0]["packages"] = [
            {"source": "main", "name": "first"}, {"source": "main", "name": "second"}
        ]
        self.plan.write_text(json.dumps(plan))
        plan["limits"]["packages"] = 1
        self.plan.write_text(json.dumps(plan))
        with self.assertRaisesRegex(PIPELINE.PipelineError, "cap is 1"):
            self.execute_batch("one")


if __name__ == "__main__":
    unittest.main()
