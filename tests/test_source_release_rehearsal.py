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
