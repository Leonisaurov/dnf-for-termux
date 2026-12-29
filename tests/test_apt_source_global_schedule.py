import importlib.util
import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "apt_global_schedule", ROOT / "scripts/build-apt-source-global-schedule.py"
)
GLOBAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GLOBAL)


class GlobalScheduleTests(unittest.TestCase):
    def test_shared_dependency_is_one_conversion_with_exact_root_edges(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = GLOBAL.PIPELINE.canonical_hash(converter)

        def package(name, version, size):
            row = {"source": "main", "name": name, "version": version,
                   "architecture": "aarch64", "sha256": hashlib.sha256(name.encode()).hexdigest(),
                   "deb_size": size, "converter_sha256": converter_hash}
            row["conversion_key"] = GLOBAL.PIPELINE.canonical_hash(row)
            return row

        shared = package("shared-lib", "1-1", 10)
        root_a = package("root-a", "1-1", 10)
        root_b = package("root-b", "1-1", 10)
        roots = []
        for root in (root_a, root_b):
            roots.append({"root": root,
                          "package_identities": [root, shared],
                          "dependency_edges": [{"parent": root["conversion_key"],
                                                "dependency": shared["conversion_key"]}],
                          "status": "pending"})
        inventory = {
            "arch": "aarch64", "source_registry": "fixture@sha",
            "source_ids": ["main"], "source_abis": {"main": "bionic"},
            "verified_sources": {}, "source_snapshots": {},
            "converter_identity": converter, "root_closures": roots,
            "verified_prior_conversion_keys": [],
            "limits": {"packages": 4, "deb_bytes": 10,
                       "single_package_bytes": 10, "job_deb_bytes": 20},
        }

        schedule = GLOBAL.build_global_schedule(inventory)
        self.assertEqual(schedule["totals"]["root_package_references_before_dedup"], 4)
        self.assertEqual(schedule["totals"]["new_unique_conversions"], 3)
        self.assertEqual(schedule["totals"]["new_unique_deb_bytes"], 30)
        self.assertEqual(schedule["totals"]["scheduled_jobs"], 2)
        self.assertEqual(len(schedule["batches"]), 3)
        shared_batches = [batch for batch in schedule["batches"]
                          if any(row["conversion_key"] == shared["conversion_key"]
                                 for row in batch["packages"])]
        self.assertEqual(len(shared_batches), 1)
        shared_key = shared["conversion_key"]
        for root in (root_a, root_b):
            root_batch = next(batch for batch in schedule["batches"]
                              if any(row["conversion_key"] == root["conversion_key"]
                                     for row in batch["packages"]))
            self.assertEqual([row["conversion_key"] for row in root_batch["prerequisites"]], [shared_key])
        roots_by_key = {root["root"]: root for root in schedule["root_closures"]}
        for root in (root_a, root_b):
            closure = roots_by_key[root["conversion_key"]]
            self.assertIn(shared["conversion_key"], closure["package_keys"])
            self.assertEqual(closure["dependency_edges"], [{
                "parent": root["conversion_key"], "dependency": shared["conversion_key"]
            }])

        inventory["verified_prior_conversion_keys"] = [shared["conversion_key"]]
        resumed = GLOBAL.build_global_schedule(inventory)
        self.assertEqual(resumed["totals"]["verified_prior_reuse"], 1)
        self.assertEqual(resumed["totals"]["new_unique_conversions"], 2)
        self.assertFalse(any(shared["conversion_key"] in batch["package_keys"]
                             for batch in resumed["batches"]))
        self.assertTrue(all(any(row["conversion_key"] == shared["conversion_key"]
                                for row in batch["prerequisites"])
                            for batch in resumed["batches"]))

    def test_prior_conversion_is_not_added_as_unrelated_batch_prerequisite(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = GLOBAL.PIPELINE.canonical_hash(converter)

        def package(name):
            row = {"source": "main", "name": name, "version": "1-1",
                   "architecture": "aarch64", "sha256": hashlib.sha256(name.encode()).hexdigest(),
                   "deb_size": 10, "converter_sha256": converter_hash}
            row["conversion_key"] = GLOBAL.PIPELINE.canonical_hash(row)
            return row

        prior, independent = package("prior-package"), package("independent-root")
        inventory = {
            "arch": "aarch64", "source_registry": "fixture@sha", "source_ids": ["main"],
            "source_abis": {"main": "bionic"}, "verified_sources": {}, "source_snapshots": {},
            "converter_identity": converter,
            "root_closures": [
                {"root": prior, "package_identities": [prior], "dependency_edges": [], "status": "pending"},
                {"root": independent, "package_identities": [independent], "dependency_edges": [], "status": "pending"},
            ],
            "verified_prior_conversion_keys": [prior["conversion_key"]],
            "limits": {"packages": 4, "deb_bytes": 100, "single_package_bytes": 200, "job_deb_bytes": 200},
        }
        schedule = GLOBAL.build_global_schedule(inventory)
        batch = next(row for row in schedule["batches"]
                     if any(pkg["conversion_key"] == independent["conversion_key"] for pkg in row["packages"]))
        self.assertEqual(batch["prerequisites"], [])

    def test_source_404_quarantine_is_exact_snapshot_scoped_and_root_local(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = GLOBAL.PIPELINE.canonical_hash(converter)

        def package(name):
            row = {"source": "main", "name": name, "version": "1-1",
                   "architecture": "aarch64", "sha256": hashlib.sha256(name.encode()).hexdigest(),
                   "deb_size": 10, "converter_sha256": converter_hash}
            row["conversion_key"] = GLOBAL.PIPELINE.canonical_hash(row)
            return row

        missing, ready = package("missing-deb"), package("ready-root")
        snapshot = "f" * 64
        inventory = {
            "arch": "aarch64", "source_registry": "fixture@sha", "source_ids": ["main"],
            "source_abis": {"main": "bionic"}, "verified_sources": {},
            "source_snapshots": {"main": snapshot}, "converter_identity": converter,
            "root_closures": [
                {"root": missing, "package_identities": [missing], "dependency_edges": [], "status": "pending"},
                {"root": ready, "package_identities": [ready], "dependency_edges": [], "status": "pending"},
            ], "verified_prior_conversion_keys": [],
            "limits": {"packages": 4, "deb_bytes": 100, "single_package_bytes": 200, "job_deb_bytes": 200},
        }
        quarantine = [{"source": "main", "name": "missing-deb", "version": "1-1",
                       "architecture": "aarch64", "sha256": missing["sha256"],
                       "source_snapshot_id": snapshot}]
        same_snapshot = GLOBAL.build_global_schedule(inventory, quarantine)
        self.assertEqual(same_snapshot["totals"]["source_404_quarantined_roots"], 1)
        self.assertEqual(len(same_snapshot["batches"]), 1)
        self.assertEqual(same_snapshot["batches"][0]["packages"][0]["name"], "ready-root")
        inventory["source_snapshots"]["main"] = "e" * 64
        refreshed = GLOBAL.build_global_schedule(inventory, quarantine)
        self.assertEqual(refreshed["totals"]["source_404_quarantined_roots"], 0)
        self.assertEqual(refreshed["totals"]["new_unique_conversions"], 2)
        self.assertEqual(len(refreshed["stale_quarantine_records"]), 1)

    def test_inventory_hard_cap_deferral_survives_globalization(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = GLOBAL.PIPELINE.canonical_hash(converter)
        item = {"source": "main", "name": "oversized", "version": "1-1",
                "architecture": "aarch64", "sha256": "d" * 64,
                "deb_size": 999, "converter_sha256": converter_hash}
        item["conversion_key"] = GLOBAL.PIPELINE.canonical_hash(item)
        inventory = {
            "arch": "aarch64", "source_registry": "fixture@sha",
            "source_ids": ["main"], "source_abis": {"main": "bionic"},
            "verified_sources": {}, "source_snapshots": {},
            "converter_identity": converter, "root_closures": [],
            "verified_prior_conversion_keys": [],
            "deferred": [{"reason": "hard-package-size-cap", "hard_cap_packages": [item]}],
            "totals": {"planned_batches": 0, "planned_jobs": 0},
            "limits": {"packages": 4, "deb_bytes": 100,
                       "single_package_bytes": 200, "job_deb_bytes": 200},
        }
        schedule = GLOBAL.build_global_schedule(inventory)
        self.assertEqual(schedule["totals"]["inventory_deferred_roots"], 1)
        self.assertEqual(schedule["totals"]["hard_cap_deferred_unique_packages"], 1)
        self.assertEqual(schedule["totals"]["deferred_unique_conversions"], 1)
        self.assertEqual(schedule["batches"], [])

    def test_cross_scc_install_identity_conflicts_are_deferred_globally(self):
        converter = {"apt_converter": "a" * 64, "source_verifier": "b" * 64,
                     "pipeline": "c" * 64}
        converter_hash = GLOBAL.PIPELINE.canonical_hash(converter)
        for arch in ("aarch64", "x86_64"):
            def package(source, name, version, digest):
                row = {"source": source, "name": name, "version": version,
                       "architecture": arch, "sha256": digest * 64,
                       "deb_size": 10, "converter_sha256": converter_hash}
                row["conversion_key"] = GLOBAL.PIPELINE.canonical_hash(row)
                return row

            official = package("main", "ca-certificates", "1:2026.12.03", "a")
            community = package("tur", "ca-certificates", "1:2025.09.09", "b")
            roots = [{"root": row, "package_identities": [row],
                      "dependency_edges": [], "status": "pending"}
                     for row in (official, community)]
            inventory = {
                "arch": arch, "source_registry": "fixture@sha",
                "source_ids": ["main", "tur"],
                "source_abis": {"main": "bionic", "tur": "bionic"},
                "verified_sources": {}, "source_snapshots": {},
                "converter_identity": converter, "root_closures": roots,
                "verified_prior_conversion_keys": [], "deferred": [],
                "totals": {"planned_batches": 2, "planned_jobs": 2},
                "limits": {"packages": 4, "deb_bytes": 100,
                           "single_package_bytes": 200, "job_deb_bytes": 200},
            }
            schedule = GLOBAL.build_global_schedule(inventory)
            self.assertEqual(schedule["batches"], [], arch)
            self.assertEqual(schedule["totals"]["deferred_unique_conversions"], 2, arch)
            self.assertEqual(schedule["totals"]["global_conflict_names"], 1, arch)
            self.assertTrue(all(root["deferred"] for root in schedule["root_closures"]), arch)


if __name__ == "__main__":
    unittest.main()
