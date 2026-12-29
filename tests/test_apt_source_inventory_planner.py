import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "apt_inventory_planner", ROOT / "scripts/plan-apt-source-inventory.py"
)
PLANNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PLANNER)


class InventoryPlannerTests(unittest.TestCase):
    def test_indexed_closure_matches_source_canary_resolution(self):
        sources = {"main": {"abi": "bionic", "priority": 100,
                            "allowed_dependencies": ["main"], "cross_abi_policy": "deny",
                            "cross_abi_allowlist": []}}
        provider = {"Package": "libchoice", "Version": "2.0-1", "Architecture": "aarch64",
                    "Filename": "pool/libchoice.deb", "Size": 2, "SHA256": "a" * 64,
                    "Provides": "virtual-choice (= 2.0-1)"}
        root = {"Package": "root", "Version": "1-1", "Architecture": "aarch64",
                "Filename": "pool/root.deb", "Size": 2, "SHA256": "b" * 64,
                "Depends": "missing | virtual-choice (= 2.0-1)"}
        for row in (root, provider):
            row.update({"_source_id": "main", "_source_abi": "bionic", "_source_priority": 100})
        indexes = {"main": [root, provider]}
        expected = PLANNER.CANARY.resolve_dependency_closure("main", root, indexes, sources, "aarch64")
        actual, _ = PLANNER.indexed_resolver(indexes, sources, "aarch64")("main", root)
        self.assertEqual([(s, p["Package"], p["Version"]) for s, p in actual],
                         [(s, p["Package"], p["Version"]) for s, p in expected])

    def test_complete_accounting_keeps_source_identity_and_blocked_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            config_path = Path(temp) / "sources.json"
            config_path.write_text(json.dumps({"source_registry": "fixture@abc", "sources": {
                "main": {"abi": "bionic", "priority": 100, "trust": "official",
                         "distribution": "stable", "component": "main",
                         "architectures": ["aarch64"], "allowed_dependencies": ["main"],
                         "cross_abi_policy": "deny", "cross_abi_allowlist": []},
                "tur": {"abi": "bionic", "priority": 70, "trust": "community",
                        "distribution": "tur", "component": "tur",
                        "architectures": ["aarch64"], "allowed_dependencies": ["tur"],
                        "cross_abi_policy": "deny", "cross_abi_allowlist": []},
            }}))

            def package(source, name, version, depends=""):
                data = f"{source}/{name}/{version}".encode()
                return {"Package": name, "Version": version, "Architecture": "aarch64",
                        "Filename": f"pool/{name}-{version}.deb", "Size": len(data),
                        "SHA256": hashlib.sha256(data).hexdigest(), "Depends": depends}

            records = {
                "main": [package("main", "shared", "1.0-1"), package("main", "shared", "2.0-1"),
                         package("main", "broken", "1-1", "missing-dep (= 1-1)")],
                "tur": [package("tur", "shared", "1.5-1")],
            }
            proof = {"key_fingerprint": "F" * 40, "inrelease_sha256": "a" * 64,
                     "index_sha256": "b" * 64}
            with patch.object(PLANNER.CANARY, "source_packages",
                              side_effect=lambda source, *_: (records[source], proof)):
                result = PLANNER.plan_inventory(config_path, "aarch64", 4, 1000)

            self.assertEqual(result["totals"]["indexed_records"], 4)
            self.assertEqual(result["totals"]["eligible_pending"], 2)
            self.assertEqual(result["totals"]["blocked"], 2)
            self.assertEqual({(item["source"], item["name"]) for item in result["eligible_pending"]},
                             {("main", "shared"), ("tur", "shared")})
            reasons = {item["reason"] for item in result["blocked"]}
            self.assertEqual(reasons, {"superseded-version", "missing-or-versioned-provider"})
            self.assertEqual(result["totals"]["planned_batches"], 2)
            self.assertEqual(result["converter_identity"]["target_arch"], "aarch64")
            self.assertEqual(
                result["converter_identity"]["bootstrap_target_policy"],
                PLANNER.PIPELINE.sha256(PLANNER.PIPELINE.APT.BOOTSTRAP_TARGET_POLICY),
            )
            self.assertEqual(
                result["converter_identity"]["bootstrap_directory_roster"],
                PLANNER.PIPELINE.sha256(PLANNER.PIPELINE.APT.BOOTSTRAP_OWNED_DIRECTORIES),
            )
            shared = next(row for row in result["source_name_collisions"] if row["name"] == "shared")
            self.assertTrue(shared["cross_source"])
            self.assertEqual(shared["preferred_within_abi"]["bionic"], "main")

    def test_large_solvable_closure_splits_dependency_first(self):
        leaf = {"Package": "leaf", "Version": "1-1", "Architecture": "aarch64",
                "Filename": "pool/leaf.deb", "Size": 10, "SHA256": "c" * 64}
        root = {"Package": "root", "Version": "1-1", "Architecture": "aarch64",
                "Filename": "pool/root.deb", "Size": 10, "SHA256": "d" * 64,
                "Depends": "leaf (= 1-1)"}
        sources = {"main": {"abi": "bionic", "priority": 100,
                            "allowed_dependencies": ["main"], "cross_abi_policy": "deny",
                            "cross_abi_allowlist": []}}
        closure, edges = PLANNER.indexed_resolver({"main": [root, leaf]}, sources, "aarch64")("main", root)
        stages = PLANNER.dependency_first_stages(closure, edges, 1, 100)
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[0]["package_keys"][0].split("/")[1], "leaf")
        self.assertEqual(stages[1]["package_keys"][0].split("/")[1], "root")

    def test_dependency_cycle_remains_atomic_and_fails_single_component_cap(self):
        left = {"Package": "left", "Version": "1-1", "Architecture": "aarch64", "Size": 2}
        right = {"Package": "right", "Version": "1-1", "Architecture": "aarch64", "Size": 2}
        closure = [("main", left), ("main", right)]
        edges = [("main/left/1-1/aarch64", "main/right/1-1/aarch64"),
                 ("main/right/1-1/aarch64", "main/left/1-1/aarch64")]
        with self.assertRaisesRegex(PLANNER.CANARY.CanaryError, "cycle-over-package-cap"):
            PLANNER.dependency_first_stages(closure, edges, 1, 20)

    def test_large_package_gets_isolated_tiered_stage_with_hard_ceiling(self):
        leaf = {"Package": "small-dep", "Version": "1-1", "Architecture": "aarch64", "Size": 4}
        large = {"Package": "large-pkg", "Version": "1-1", "Architecture": "aarch64", "Size": 20}
        closure = [("main", leaf), ("main", large)]
        edges = [("main/large-pkg/1-1/aarch64", "main/small-dep/1-1/aarch64")]
        stages = PLANNER.dependency_first_stages(closure, edges, 4, 10, 25)
        self.assertEqual([s["package_keys"] for s in stages], [
            ["main/small-dep/1-1/aarch64"], ["main/large-pkg/1-1/aarch64"]
        ])
        self.assertTrue(stages[1]["large_singleton"])
        self.assertEqual(stages[1]["deb_download_bytes"], 20)
        with self.assertRaisesRegex(PLANNER.CANARY.CanaryError, "single-package-over-hard-cap"):
            PLANNER.dependency_first_stages(closure, edges, 4, 10, 19)

    def test_job_budget_must_cover_hard_singleton_cap(self):
        with self.assertRaisesRegex(ValueError, "job payload cap"):
            PLANNER.plan_inventory(Path("/unused"), "aarch64", 4, 10,
                                   max_single_package_bytes=20, max_job_deb_bytes=19)


if __name__ == "__main__":
    unittest.main()
