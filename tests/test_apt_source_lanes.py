import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "apt_source_lanes", ROOT / "scripts/build-apt-source-lanes.py"
)
LANES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LANES)
RUNNER_SPEC = importlib.util.spec_from_file_location(
    "run_apt_source_lane", ROOT / "scripts/run-apt-source-lane.py"
)
RUNNER = importlib.util.module_from_spec(RUNNER_SPEC)
RUNNER_SPEC.loader.exec_module(RUNNER)


class SourceLaneTests(unittest.TestCase):
    def fixture(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = LANES.PIPELINE.canonical_hash(converter)

        def package(source, name, version="1.0-1", arch="aarch64", size=10):
            digest = hashlib.sha256(f"{source}:{name}:{version}:{arch}".encode()).hexdigest()
            row = {"source": source, "name": name, "version": version,
                   "architecture": arch, "sha256": digest, "deb_size": size,
                   "converter_sha256": converter_hash}
            row["conversion_key"] = LANES.PIPELINE.canonical_hash(row)
            return row

        common = package("main", "common-prereq")
        foo_main = package("main", "conflict-lib", "1.0-1")
        foo_tur = package("tur", "conflict-lib", "2.0-1")
        roots = []
        for source, variant in (("main", foo_main), ("main", foo_main),
                                ("tur", foo_tur), ("tur", foo_tur)):
            index = sum(1 for row in roots if row["root"]["source"] == source)
            root = package(source, f"{source}-root-{index + 1}")
            items = [root, variant, common]
            keys = {item["name"]: item["conversion_key"] for item in items}
            roots.append({
                "root": root, "package_identities": items,
                "dependency_edges": [
                    {"parent": root["conversion_key"], "dependency": variant["conversion_key"]},
                    {"parent": variant["conversion_key"], "dependency": common["conversion_key"]},
                ], "status": "pending",
            })
        return {
            "schema": 1, "arch": "aarch64", "source_registry": "fixture@sha",
            "source_ids": ["main", "tur"],
            "source_abis": {"main": "bionic", "tur": "bionic"},
            "verified_sources": {"main": {"index_sha256": "1" * 64},
                                 "tur": {"index_sha256": "2" * 64}},
            "source_snapshots": {"main": {"snapshot_id": "main-snapshot"},
                                 "tur": {"snapshot_id": "tur-snapshot"}},
            "converter_identity": converter, "root_closures": roots,
            "verified_prior_conversion_keys": [], "deferred": [],
            "limits": {"packages": 4, "deb_bytes": 100,
                       "single_package_bytes": 200, "job_deb_bytes": 200},
        }, common

    def test_conflicting_variants_get_isolated_lanes_and_shared_prerequisite_is_deduped_per_lane(self):
        inventory, common = self.fixture()
        plan = LANES.build_lanes(inventory)
        self.assertEqual(plan["totals"]["lane_count"], 2)
        self.assertEqual(plan["totals"]["scheduled_roots"], 4)
        self.assertEqual(plan["totals"]["cross_lane_duplicate_keys"], 1)
        self.assertEqual(plan["totals"]["globally_unique_conversion_keys"], 7)
        self.assertEqual(plan["totals"]["duplicate_cross_lane_deb_bytes"], common["deb_size"])
        self.assertEqual(plan["totals"]["lane_deferred_unique_conversions"], 0)
        self.assertTrue(all(lane["schedule"]["totals"]["global_conflict_names"] == 0
                            for lane in plan["lanes"]))
        for lane in plan["lanes"]:
            occurrences = sum(common["conversion_key"] in batch["package_keys"]
                              for batch in lane["schedule"]["batches"])
            self.assertEqual(occurrences, 1)
        again = LANES.build_lanes(inventory)
        self.assertEqual([lane["id"] for lane in plan["lanes"]],
                         [lane["id"] for lane in again["lanes"]])

    def test_internally_conflicting_and_incomplete_roots_are_rejected(self):
        inventory, _common = self.fixture()
        row = dict(inventory["root_closures"][0])
        bad_variant = dict(inventory["root_closures"][2]["package_identities"][1])
        bad_variant["version"] = "9.9-1"
        bad_variant["conversion_key"] = LANES.PIPELINE.canonical_hash({
            key: bad_variant[key] for key in
            ("source", "name", "version", "architecture", "sha256", "converter_sha256")
        } | {"deb_size": bad_variant["deb_size"]})
        row["package_identities"] = row["package_identities"] + [bad_variant]
        inventory["root_closures"].append(row)
        incomplete = dict(inventory["root_closures"][1])
        incomplete["dependency_edges"] = [{"parent": "missing", "dependency": "also-missing"}]
        inventory["root_closures"].append(incomplete)
        plan = LANES.build_lanes(inventory)
        self.assertEqual(plan["totals"]["rejected_roots"], 2)
        self.assertTrue(any("conflicting install identities" in row["reason"]
                            for row in plan["rejected_roots"]))
        self.assertTrue(any("dependency edge escapes" in row["reason"]
                            for row in plan["rejected_roots"]))

    def test_lane_execution_paths_cannot_share_output_or_checkpoint(self):
        inventory, _common = self.fixture()
        lanes = LANES.build_lanes(inventory)["lanes"]
        first = LANES.lane_execution_paths(lanes[0]["id"], Path("work"),
                                           Path("out"), Path("checkpoints"))
        second = LANES.lane_execution_paths(lanes[1]["id"], Path("work"),
                                            Path("out"), Path("checkpoints"))
        self.assertEqual(len(set(first)), 3)
        self.assertEqual(len(set(second)), 3)
        self.assertTrue(set(first).isdisjoint(second))
        with self.assertRaisesRegex(ValueError, "invalid lane identifier"):
            LANES.lane_execution_paths("../escape", Path("work"), Path("out"), Path("cp"))

    def test_lane_runner_selects_its_own_schedule_output_and_checkpoint(self):
        inventory, _common = self.fixture()
        plan = LANES.build_lanes(inventory)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan_dir = root / "plans"
            plan_dir.mkdir()
            for lane in plan["lanes"]:
                (plan_dir / lane["schedule_file"]).write_text(json.dumps(lane["schedule"]))
                del lane["schedule"]
            manifest_path = plan_dir / "lanes-aarch64.json"
            manifest_path.write_text(json.dumps(plan))
            observed = []

            def fake_run(config, schedule, batch, arch, work, out, checkpoint):
                observed.append((schedule, batch, work, out, checkpoint))
                return {"batch": batch}

            with patch.object(RUNNER.PIPELINE, "run_batch", fake_run):
                for lane in plan["lanes"]:
                    batch = json.loads((plan_dir / lane["schedule_file"]).read_text())["batches"][0]["id"]
                    result = RUNNER.execute(
                        manifest_path, lane["id"], "aarch64", root / "work",
                        root / "out", root / "checkpoints", [batch],
                    )
                    self.assertEqual(result, [{"batch": batch}])
                first_lane = plan["lanes"][0]
                schedule_path = plan_dir / first_lane["schedule_file"]
                changed_schedule = json.loads(schedule_path.read_text())
                changed_schedule["batches"].clear()
                schedule_path.write_text(json.dumps(changed_schedule))
                with self.assertRaisesRegex(ValueError, "provenance"):
                    RUNNER.execute(
                        manifest_path, first_lane["id"], "aarch64", root / "work",
                        root / "out", root / "checkpoints", ["not-in-schedule"],
                    )
            self.assertEqual(len(observed), 2)
            self.assertNotEqual(observed[0][0], observed[1][0])
            self.assertTrue(set(observed[0][2:]).isdisjoint(observed[1][2:]))

    def test_resumable_lane_execution_keeps_independent_batches_after_one_failure(self):
        inventory, _common = self.fixture()
        plan = LANES.build_lanes(inventory)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            plan_dir = root / "plans"
            plan_dir.mkdir()
            for lane in plan["lanes"]:
                (plan_dir / lane["schedule_file"]).write_text(json.dumps(lane["schedule"]))
                del lane["schedule"]
            manifest_path = plan_dir / "lanes-aarch64.json"
            manifest_path.write_text(json.dumps(plan))
            lane = plan["lanes"][0]
            schedule = json.loads((plan_dir / lane["schedule_file"]).read_text())
            batch_ids = [row["id"] for row in schedule["batches"][:2]]
            self.assertEqual(len(batch_ids), 2)

            def fake_run(_config, _schedule, batch, _arch, _work, _out, _checkpoint):
                if batch == batch_ids[0]:
                    raise RUNNER.PIPELINE.PipelineError("fixture 404")
                return {"batch": batch}

            with patch.object(RUNNER.PIPELINE, "run_batch", fake_run):
                completed, failed = RUNNER.execute_resumable(
                    manifest_path, lane["id"], "aarch64", root / "work", root / "out",
                    root / "checkpoints", batch_ids,
                )
            self.assertEqual([row["batch"] for row in completed], [batch_ids[1]])
            self.assertEqual([row["batch_id"] for row in failed], [batch_ids[0]])


if __name__ == "__main__":
    unittest.main()
