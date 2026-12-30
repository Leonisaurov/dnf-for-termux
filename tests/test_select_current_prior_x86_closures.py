from __future__ import annotations

import importlib.machinery
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SELECTOR = importlib.machinery.SourceFileLoader(
    "select_current_prior_x86_closures_test",
    str(ROOT / "scripts" / "select-current-prior-x86-closures.py"),
).load_module()


def ident(source: str, name: str, version: str, key: str) -> dict:
    return {"source": source, "name": name, "version": version, "architecture": "x86_64",
            "conversion_key": key, "sha256": key * 64 if len(key) == 1 else "a" * 64,
            "deb_size": 100}


def closure(root: dict, *deps: dict) -> dict:
    return {"root": root, "package_identities": [root, *deps], "dependency_edges": []}


class CurrentPriorClosureTests(unittest.TestCase):
    def test_rebinds_current_cached_roots_and_drops_two_changed_old_roots(self) -> None:
        cached = ident("termux-main", "stable", "1", "cached")
        dep = ident("termux-main", "new-dep", "1", "dep")
        changed_old = ident("termux-main", "openssh", "10.6p2-2", "old-ssh")
        changed_new = ident("termux-main", "openssh", "10.7", "new-ssh")
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": ["cached"],
                     "root_closures": [closure(cached, dep), closure(changed_new)]}
        previous = {"arch": "x86_64", "root_closures": [closure(cached), closure(changed_old)]}
        result, report = SELECTOR.select(inventory, previous)
        self.assertEqual(result["root_closures"], [closure(cached, dep)])
        self.assertEqual(report["stale_root_names"], ["termux-main/openssh/10.6p2-2/x86_64"])
        self.assertEqual(report["current_closure_keys"], 2)

    def test_keeps_unresolvable_byte_matched_cache_rows_historical(self) -> None:
        cached = ident("termux-main", "unresolvable", "1", "cached")
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": ["cached"],
                     "root_closures": [],
                     "blocked": [{"source": "termux-main", "name": "unresolvable", "version": "1",
                                  "reason": "missing-or-versioned-provider", "detail": "missing dependency"}]}
        previous = {"arch": "x86_64", "root_closures": [closure(cached)]}
        result, report = SELECTOR.select(inventory, previous)
        self.assertEqual(result["verified_prior_conversion_keys"], [])
        self.assertEqual(report["historical_only_cached_keys"], 1)
        self.assertEqual(report["historical_only_cached_packages"][0]["current_planner_status"]["reason"],
                         "missing-or-versioned-provider")

    def test_rebinds_same_signed_source_identity_for_rebuild_after_converter_change(self) -> None:
        old_root = ident("termux-main", "ncurses", "6.6-1", "a")
        current_root = {**old_root, "conversion_key": "new-converter-key"}
        dependency = ident("termux-main", "libncurses", "6.6-1", "b")
        current_closure = closure(current_root, dependency)
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": [],
                     "root_closures": [current_closure]}
        previous = {"arch": "x86_64", "root_closures": [closure(old_root)]}

        result, report = SELECTOR.select(inventory, previous)

        self.assertEqual(result["root_closures"], [current_closure])
        self.assertEqual(result["verified_prior_conversion_keys"], [])
        self.assertEqual(report["current_source_identity_roots"], 1)
        self.assertEqual(report["current_exact_converter_cache_roots"], 0)
        self.assertEqual(report["current_source_roots_requiring_rebuild"], 1)
        self.assertEqual(report["stale_or_changed_root_closures"], 0)
