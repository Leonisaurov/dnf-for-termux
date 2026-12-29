import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


pruner = load("prune_rpm_release_assets", ROOT / "scripts/prune-rpm-release-assets.py")
catalog_builder = load("build_source_release_catalog", ROOT / "scripts/build-source-release-catalog.py")
checkpoint_reattester = load("reattest_apt_source_checkpoint", ROOT / "scripts/reattest-apt-source-checkpoint.py")
tranche_packager = load("package_apt_source_tranches", ROOT / "scripts/package-apt-source-tranches.py")


class SourceReleaseRehearsalTests(unittest.TestCase):
    def test_same_name_survives_in_distinct_source_views_but_not_one_view(self):
        seen = set()
        catalog_builder.add_unique_source_name(seen, "termux-main", "aarch64", "box2d")
        catalog_builder.add_unique_source_name(seen, "termux-x11", "aarch64", "box2d")
        self.assertEqual(len(seen), 2)
        with self.assertRaises(catalog_builder.CatalogError):
            catalog_builder.add_unique_source_name(seen, "termux-main", "aarch64", "box2d")

    def test_checkpoint_reattester_uses_source_qualified_exact_identity(self):
        self.assertEqual(checkpoint_reattester.package_key("termux-main", "box2d", "3.2.0-1", "aarch64"),
                         "termux-main/box2d/3.2.0-1/aarch64")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "good.rpm").write_bytes(b"fixture")
            self.assertEqual(checkpoint_reattester.checked_child(root, "good.rpm"), root / "good.rpm")
            with self.assertRaises(checkpoint_reattester.ReattestError):
                checkpoint_reattester.checked_child(root, "../escape.rpm")

    def test_final_signed_manifest_shape_is_count_and_signer_pinned(self):
        row = {"source": "termux-main", "name": "fixture", "version": "1-1",
               "architecture": "aarch64", "deb_sha256": "a" * 64,
               "rpm_sha256_signed": "b" * 64, "rpm_size_signed": 1234,
               "rpm_signer_fingerprint": "1D8B5476E72BA2A1FE0BA6D0B64671A2146E8389"}
        manifest = {"artifact_state": "rpms-signed-and-hashed", "package_count": 1,
                    "packages": [row]}
        checked = checkpoint_reattester.validate_final_manifest(
            manifest, 1, "1D8B5476E72BA2A1FE0BA6D0B64671A2146E8389"
        )
        self.assertEqual(len(checked), 1)
        with self.assertRaisesRegex(checkpoint_reattester.ReattestError, "count differs"):
            checkpoint_reattester.validate_final_manifest(
                manifest, 470, "1D8B5476E72BA2A1FE0BA6D0B64671A2146E8389"
            )
        with self.assertRaisesRegex(checkpoint_reattester.ReattestError, "signer differs"):
            checkpoint_reattester.validate_final_manifest(manifest, 1, "F" * 40)

    def test_tranche_export_preserves_exact_signed_and_unsigned_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache" / "termux-main"
            output = root / "output" / "termux-main"
            cache.mkdir(parents=True)
            output.mkdir(parents=True)
            (cache / "fixture.rpm").write_bytes(b"unsigned fixture")
            (output / "fixture.rpm").write_bytes(b"signed fixture")
            unsigned_hash = tranche_packager.sha256(cache / "fixture.rpm")
            signed_hash = tranche_packager.sha256(output / "fixture.rpm")
            row = {"source": "termux-main", "name": "fixture", "version": "1-1",
                   "architecture": "aarch64", "deb_sha256": "a" * 64,
                   "rpm_filename": "fixture.rpm", "rpm_sha256_signed": signed_hash,
                   "rpm_sha256_unsigned": unsigned_hash, "rpm_size_signed": 14,
                   "deb_size": 12}
            previous = {"packages": []}
            checkpoint = {"converter_sha256": "c" * 64, "source_snapshots": {"termux-main": "snap"},
                          "packages": {"termux-main/fixture/1-1/aarch64":
                                       {"rpm_filename": "fixture.rpm",
                                        "rpm_sha256_unsigned": unsigned_hash,
                                        "batch_ids": ["batch-1"]}}}
            schedule = {"jobs": [{"id": "job-0001", "batch_ids": ["batch-1"]},
                                 {"id": "job-0002", "batch_ids": []},
                                 {"id": "job-0003", "batch_ids": []}]}
            manifest = {"arch": "aarch64", "source_registry": "fixture", "packages": [row]}
            prior_artifact = {"id": 10, "run_id": 20, "digest": "sha256:" + "d" * 64,
                              "name": "prior"}
            paths = {}
            for name, value in (("previous", previous), ("checkpoint", checkpoint),
                                ("schedule", schedule), ("manifest", manifest),
                                ("prior", prior_artifact)):
                paths[name] = root / f"{name}.json"
                paths[name].write_text(json.dumps(value))
            args = type("Args", (), {
                "manifest": paths["manifest"], "previous_manifest": paths["previous"],
                "checkpoint": paths["checkpoint"], "schedule": paths["schedule"],
                "cache_root": root / "cache", "output_root": root / "output",
                "prior_artifact": paths["prior"], "export_root": root / "export",
            })()
            result = tranche_packager.export(args)
            self.assertEqual(result["new_distinct_packages"], 1)
            exported = json.loads((root / "export/job-0001-signed/tranche-manifest.json").read_text())
            self.assertEqual(exported["packages"][0]["rpm_sha256_signed"], signed_hash)
            self.assertEqual(exported["packages"][0]["rpm_sha256_unsigned"], unsigned_hash)
            (cache / "fixture.rpm").write_bytes(b"corrupted")
            with self.assertRaises(tranche_packager.TrancheError):
                tranche_packager.export(args)

    def test_pruner_union_accepts_only_published_source_qualified_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            current = Path(directory) / "current.json"
            retained = Path(directory) / "retained.json"
            main_url = "https://github.com/Leonisaurov/dnf-for-termux/releases/download/r1/main--box2d-a.rpm"
            x11_url = "https://github.com/Leonisaurov/dnf-for-termux/releases/download/r1/x11--box2d-b.rpm"
            current.write_text(json.dumps({"packages": {"box2d": {"asset_url": main_url}}}))
            retained.write_text(json.dumps({"packages_by_identity": {
                "x11-box2d": {"asset": {"asset_url": x11_url}}
            }}))
            refs = pruner.catalog_asset_urls(current, "Leonisaurov/dnf-for-termux")
            refs |= pruner.catalog_asset_urls(retained, "Leonisaurov/dnf-for-termux")
            self.assertEqual(refs, {main_url, x11_url})
            pruner.preflight_referenced_assets(refs, refs | {"unused"})
            with self.assertRaises(pruner.PruneError):
                pruner.preflight_referenced_assets(refs, {main_url})

    def test_pruner_rejects_rehearsal_intended_urls_and_foreign_catalog_links(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text(json.dumps({"packages_by_identity": {
                "one": {"asset": {"intended_url": "https://github.com/Leonisaurov/dnf-for-termux/releases/download/r1/x.rpm"}}
            }}))
            with self.assertRaises(pruner.PruneError):
                pruner.catalog_asset_urls(path, "Leonisaurov/dnf-for-termux")
            path.write_text(json.dumps({"packages": {"one": {
                "asset_url": "https://github.com/someone/else/releases/download/r1/x.rpm"
            }}}))
            with self.assertRaises(pruner.PruneError):
                pruner.catalog_asset_urls(path, "Leonisaurov/dnf-for-termux")


if __name__ == "__main__":
    unittest.main()
