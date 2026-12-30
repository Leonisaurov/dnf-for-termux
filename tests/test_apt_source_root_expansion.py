from __future__ import annotations

import unittest
import importlib.machinery
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXPANSION = importlib.machinery.SourceFileLoader(
    "select_apt_source_root_expansion_test",
    str(ROOT / "scripts" / "select-apt-source-root-expansion.py"),
).load_module()
expand = EXPANSION.expand


def package(source: str, name: str, size: int = 100) -> dict:
    key = f"{source}/{name}/1/x86_64"
    return {"source": source, "name": name, "version": "1", "architecture": "x86_64",
            "conversion_key": key, "deb_size": size}


def closure(root: dict, *packages: dict) -> dict:
    return {"root": root, "package_identities": [root, *packages], "dependency_edges": []}


class RootExpansionTests(unittest.TestCase):
    def test_selects_deterministic_unique_closures_within_byte_budget(self) -> None:
        base_root = package("termux-main", "already")
        base = {"arch": "x86_64", "root_closures": [closure(base_root)]}
        shared = package("termux-main", "shared")
        candidates = {"arch": "x86_64", "root_closures": [
            closure(package("termux-main", "b-root"), shared),
            closure(package("termux-main", "a-root"), shared),
            closure(package("termux-main", "0-large", 300),),
        ]}
        expanded, report = expand(base, candidates, 3, 1000, 256, 10)
        self.assertEqual([row["root"]["name"] for row in expanded["root_closures"]],
                         ["already", "a-root", "b-root"])
        self.assertEqual(report["new_unique_conversion_count"], 3)
        self.assertEqual(report["skipped_oversized_root_count"], 1)
        self.assertEqual(report["new_deb_bytes"], 300)

    def test_fails_closed_when_target_does_not_fit_limits(self) -> None:
        base_root = package("termux-main", "already")
        base = {"arch": "x86_64", "root_closures": [closure(base_root)]}
        candidates = {"arch": "x86_64", "root_closures": [
            closure(package("termux-main", "too-large", 1000)),
        ]}
        with self.assertRaisesRegex(ValueError, "bounded root selection reached only 0/1") as caught:
            expand(base, candidates, 1, 500, 256, 10)
        self.assertFalse(caught.exception.report["target_met"])
        self.assertEqual(caught.exception.report["new_unique_conversion_count"], 0)

    def test_cli_persists_strict_shortfall_report_before_nonzero_exit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            base_root = package("termux-main", "already")
            candidates = closure(package("termux-main", "too-large", 1000))
            base_path, inventory_path = root / "base.json", root / "inventory.json"
            out_path, report_path = root / "partial.json", root / "shortfall.json"
            import json
            base_path.write_text(json.dumps({"arch": "x86_64", "root_closures": [closure(base_root)]}))
            inventory_path.write_text(json.dumps({"arch": "x86_64", "root_closures": [candidates]}))
            previous = sys.argv
            try:
                sys.argv = ["selector", "--base", str(base_path), "--inventory", str(inventory_path),
                            "--target-new-conversions", "1", "--max-new-deb-bytes", "500",
                            "--max-single-deb-bytes", "256", "--max-root-additions", "10",
                            "--out", str(out_path), "--report", str(report_path)]
                with self.assertRaises(SystemExit):
                    EXPANSION.main()
            finally:
                sys.argv = previous
            report = json.loads(report_path.read_text())
            self.assertFalse(report["target_met"])
            self.assertEqual(report["new_unique_conversion_count"], 0)
            self.assertTrue(out_path.is_file())

    def test_required_root_is_retained_even_when_its_bytes_are_already_in_base(self) -> None:
        shared = package("termux-main", "dbus")
        base_root = package("termux-main", "base")
        base = {"arch": "x86_64", "root_closures": [closure(base_root, shared)]}
        required = closure(shared)
        extra = closure(package("termux-main", "other"))
        inventory = {"arch": "x86_64", "root_closures": [required, extra]}
        expanded, report = expand(base, inventory, 1, 1000, 256, 10,
                                  ["termux-main/dbus"])
        self.assertEqual([row["root"]["name"] for row in expanded["root_closures"]],
                         ["base", "dbus", "other"])
        self.assertEqual(report["required_roots"], ["termux-main/dbus"])
        self.assertEqual(report["new_unique_conversion_count"], 1)

    def test_marginal_byte_selection_prioritizes_more_new_keys_per_budget(self) -> None:
        base = {"arch": "x86_64", "root_closures": [closure(package("termux-main", "base"))]}
        expensive = closure(package("termux-main", "large", 350),
                            package("termux-main", "large-dep", 50))
        small_a = closure(package("termux-main", "a", 100))
        small_b = closure(package("termux-main", "b", 100))
        inventory = {"arch": "x86_64", "root_closures": [expensive, small_a, small_b]}
        expanded, report = expand(base, inventory, 2, 250, 400, 10)
        names = [row["root"]["name"] for row in expanded["root_closures"]]
        self.assertEqual(names, ["base", "a", "b"])
        self.assertEqual(report["new_unique_conversion_count"], 2)
        self.assertEqual(report["new_deb_bytes"], 200)

    def test_expansion_uses_current_snapshot_limits_and_verified_cache_keys(self) -> None:
        base_root = package("termux-main", "prior")
        base = {"arch": "x86_64", "limits": {"single_package_bytes": 32},
                "root_closures": [closure(base_root)]}
        new_root = package("termux-main", "new")
        inventory = {"arch": "x86_64", "limits": {"single_package_bytes": 512},
                     "verified_prior_conversion_keys": [base_root["conversion_key"]],
                     "source_snapshots": {"termux-main": {"index_sha256": "b" * 64}},
                     "root_closures": [closure(base_root), closure(new_root)]}
        expanded, report = expand(base, inventory, 1, 1000, 512, 10)
        self.assertEqual(expanded["limits"], inventory["limits"])
        self.assertEqual(expanded["verified_prior_conversion_keys"], [base_root["conversion_key"]])
        self.assertEqual(expanded["source_snapshots"], inventory["source_snapshots"])
        self.assertEqual(report["new_unique_conversion_count"], 1)

    def test_current_dependency_added_to_cached_root_counts_as_new_work(self) -> None:
        prior_root = package("termux-main", "cached-root")
        new_dependency = package("termux-main", "new-dependency", 500)
        current_closure = closure(prior_root, new_dependency)
        base = {"arch": "x86_64", "root_closures": [current_closure]}
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [prior_root["conversion_key"]],
                     "root_closures": [current_closure]}
        expanded, report = expand(base, inventory, 1, 1000, 1000, 10)
        self.assertEqual(report["new_unique_conversion_count"], 1)
        self.assertEqual(report["new_deb_bytes"], new_dependency["deb_size"])
        self.assertEqual(expanded["root_closures"], [current_closure])

    def test_required_root_and_baseline_dependency_share_one_hard_byte_budget(self) -> None:
        base_root = package("termux-main", "cached", 10)
        baseline_dependency = package("termux-main", "new-dep", 70)
        required = closure(package("termux-main", "required", 40))
        base = {"arch": "x86_64", "root_closures": [closure(base_root, baseline_dependency)]}
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [base_root["conversion_key"]],
                     "root_closures": [required]}
        with self.assertRaisesRegex(ValueError, "required root exceeds the selected DEB byte budget"):
            expand(base, inventory, 2, 100, 100, 10, ["termux-main/required"])

    def test_required_root_exactly_fills_remaining_budget(self) -> None:
        base_root = package("termux-main", "cached", 10)
        baseline_dependency = package("termux-main", "new-dep", 70)
        required = closure(package("termux-main", "required", 30))
        base = {"arch": "x86_64", "root_closures": [closure(base_root, baseline_dependency)]}
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [base_root["conversion_key"]],
                     "root_closures": [required]}
        expanded, report = expand(base, inventory, 2, 100, 100, 10,
                                  ["termux-main/required"])
        self.assertEqual(report["new_unique_conversion_count"], 2)
        self.assertEqual(report["new_deb_bytes"], 100)
        self.assertEqual(len(expanded["root_closures"]), 2)

    def test_required_closure_does_not_charge_verified_dependency_twice(self) -> None:
        cached = package("termux-main", "cached", 70)
        base = {"arch": "x86_64", "root_closures": [closure(cached)]}
        required = closure(package("termux-main", "required", 40), cached)
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [cached["conversion_key"]],
                     "root_closures": [required]}
        expanded, report = expand(base, inventory, 1, 40, 100, 10,
                                  ["termux-main/required"])
        self.assertEqual(report["new_unique_conversion_count"], 1)
        self.assertEqual(report["new_deb_bytes"], 40)
        self.assertEqual(len(expanded["root_closures"]), 2)

    def test_exact_source_conflict_exclusions_remove_only_matching_closures(self) -> None:
        blocked = package("termux-x11", "supertux-data", 271)
        blocked["sha256"] = "a" * 64
        safe = package("termux-main", "safe-root", 100)
        base = {"arch": "x86_64", "root_closures": [closure(package("termux-main", "cached"))]}
        cached = base["root_closures"][0]["root"]["conversion_key"]
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [cached],
                     "root_closures": [closure(blocked), closure(safe)]}
        exclusion = {"source": "termux-x11", "name": "supertux-data", "version": "1",
                     "architecture": "x86_64", "sha256": "a" * 64,
                     "reason": "fixture exact conflict"}
        expanded, report = expand(base, inventory, 1, 200, 200, 10,
                                  excluded_packages=[exclusion])
        self.assertEqual([row["root"]["name"] for row in expanded["root_closures"]],
                         ["cached", "safe-root"])
        self.assertEqual(report["excluded_candidate_root_count"], 1)
        self.assertEqual(report["excluded_package_identities"], [exclusion])

    def test_absent_exact_exclusion_is_reported_as_stale_not_applied_to_other_versions(self) -> None:
        base_root = package("termux-main", "cached")
        current = package("termux-x11", "supertux-data", 271)
        current["version"] = "2"
        current["sha256"] = "b" * 64
        base = {"arch": "x86_64", "root_closures": [closure(base_root)]}
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [base_root["conversion_key"]],
                     "root_closures": [closure(current)]}
        old_exclusion = {"source": "termux-x11", "name": "supertux-data", "version": "1",
                         "architecture": "x86_64", "sha256": "a" * 64,
                         "reason": "older exact identity had a mode conflict"}
        expanded, report = expand(base, inventory, 1, 500, 500, 10,
                                  excluded_packages=[old_exclusion])
        self.assertEqual([row["root"]["version"] for row in expanded["root_closures"]], ["1", "2"])
        self.assertEqual(report["stale_excluded_package_identities"], [old_exclusion])


if __name__ == "__main__":
    unittest.main()
