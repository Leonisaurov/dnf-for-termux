from __future__ import annotations

import hashlib
import importlib.machinery
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SEED = importlib.machinery.SourceFileLoader(
    "seed_verified_x86_resume_test",
    str(ROOT / "scripts" / "seed-verified-x86-resume.py"),
).load_module()


class SeedVerifiedX86ResumeTests(unittest.TestCase):
    def test_seeds_only_exact_prior_packages_referenced_by_each_lane(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            converter = {"policy": "fixture"}
            snapshot = {"snapshot_id": "signed-snapshot-1"}
            data = b"exact prior unsigned rpm bytes"
            digest = hashlib.sha256(data).hexdigest()
            selected_row = {
                "source": "termux-main", "name": "ncurses", "version": "6.6-1",
                "architecture": "x86_64", "deb_sha256": "a" * 64, "deb_size": 123,
                "rpm_filename": "ncurses-6.6-1.x86_64.rpm",
                "rpm_sha256_unsigned": digest, "snapshot_id": "old-snapshot",
                "converter_sha256": converter,
            }
            unrelated_row = {**selected_row, "name": "unrelated", "rpm_filename": "other.rpm",
                             "deb_sha256": "b" * 64, "rpm_sha256_unsigned": "c" * 64}
            selected_key = SEED.conversion_key(selected_row, converter)
            unrelated_key = SEED.conversion_key(unrelated_row, converter)
            prior = {"arch": "x86_64", "source_registry": "registry",
                     "converter_sha256": converter,
                     "packages": {SEED.package_key(selected_row): selected_row,
                                  SEED.package_key(unrelated_row): unrelated_row}}
            inventory = {"arch": "x86_64", "source_registry": "registry",
                         "converter_identity": converter,
                         "pipeline_source_snapshots": {"termux-main": snapshot},
                         # The inventory can contain exact prior cache hits from roots
                         # that were not chosen for this bounded conversion tranche.
                         "verified_prior_conversion_keys": [selected_key, unrelated_key]}
            lane_id = "lane-x86_64-0123456789abcdef"
            lane = {"id": lane_id, "schedule_file": f"{lane_id}.json",
                    "conversion_keys": [selected_key]}
            inventory_path, lane_manifest_path = root / "inventory.json", root / "lanes.json"
            prior_path = root / "prior.json"
            inventory_path.write_text(json.dumps(inventory))
            lane_manifest_path.write_text(json.dumps({"arch": "x86_64", "lanes": [lane]}))
            prior_path.write_text(json.dumps(prior))
            lanes_dir = root / "lanes"
            lanes_dir.mkdir()
            (lanes_dir / lane["schedule_file"]).write_text("{}\n")
            prior_cache = root / "prior-cache" / "termux-main"
            prior_cache.mkdir(parents=True)
            (prior_cache / selected_row["rpm_filename"]).write_bytes(data)

            report = SEED.seed_lanes(inventory_path, lane_manifest_path, lanes_dir,
                prior_path, root / "prior-cache", root / "work", root / "checkpoints")

            checkpoint = json.loads((root / "checkpoints" / f"{lane_id}.json").read_text())
            self.assertEqual(set(checkpoint["packages"]), {SEED.package_key(selected_row)})
            self.assertEqual(checkpoint["packages"][SEED.package_key(selected_row)]["snapshot_id"],
                             "signed-snapshot-1")
            cached = root / "work" / lane_id / "rpm-cache" / "termux-main" / selected_row["rpm_filename"]
            self.assertEqual(cached.read_bytes(), data)
            self.assertEqual(report["prior_verified_conversion_keys"], 1)
            self.assertEqual(report["all_inventory_prior_keys"], 2)
            self.assertEqual(report["unselected_inventory_prior_keys"], 1)
            self.assertEqual(report["lanes_seeded"], 1)
            self.assertNotIn(unrelated_key, checkpoint["packages"])

    def test_converter_identity_change_rebuilds_source_matches_without_reusing_old_rpms(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_converter = {"source_verifier": "old"}
            current_converter = {"source_verifier": "new"}
            row = {
                "source": "termux-main", "name": "ncurses", "version": "6.6-1",
                "architecture": "x86_64", "deb_sha256": "a" * 64, "deb_size": 123,
                "rpm_filename": "ncurses-6.6-1.x86_64.rpm",
                "rpm_sha256_unsigned": hashlib.sha256(b"old converter output").hexdigest(),
                "snapshot_id": "old-snapshot", "converter_sha256": old_converter,
            }
            prior_key = SEED.package_key(row)
            current_key = SEED.conversion_key(row, current_converter)
            prior = {"arch": "x86_64", "source_registry": "registry",
                     "converter_sha256": old_converter, "packages": {prior_key: row}}
            inventory = {"arch": "x86_64", "source_registry": "registry",
                         "converter_identity": current_converter,
                         "pipeline_source_snapshots": {"termux-main": {"snapshot_id": "current"}},
                         "verified_prior_conversion_keys": []}
            lane_id = "lane-x86_64-0123456789abcdef"
            lane = {"id": lane_id, "schedule_file": f"{lane_id}.json",
                    "conversion_keys": [current_key]}
            inventory_path, lanes_path, prior_path = root / "inventory.json", root / "lanes.json", root / "prior.json"
            inventory_path.write_text(json.dumps(inventory))
            lanes_path.write_text(json.dumps({"arch": "x86_64", "lanes": [lane]}))
            prior_path.write_text(json.dumps(prior))
            lanes_dir = root / "lanes"
            lanes_dir.mkdir()
            (lanes_dir / lane["schedule_file"]).write_text("{}\n")
            prior_cache = root / "prior-cache" / "termux-main"
            prior_cache.mkdir(parents=True)
            (prior_cache / row["rpm_filename"]).write_bytes(b"old converter output")

            report = SEED.seed_lanes(inventory_path, lanes_path, lanes_dir, prior_path,
                root / "prior-cache", root / "work", root / "checkpoints")

            checkpoint = json.loads((root / "checkpoints" / f"{lane_id}.json").read_text())
            self.assertEqual(checkpoint["packages"], {})
            self.assertFalse((root / "work" / lane_id / "rpm-cache").exists())
            self.assertEqual(report["prior_source_identity_matches_selected"], 1)
            self.assertEqual(report["prior_verified_conversion_keys"], 0)
            self.assertEqual(report["prior_source_matches_rebuild_required"], 1)
            self.assertFalse(report["prior_converter_identity_compatible"])


if __name__ == "__main__":
    unittest.main()
