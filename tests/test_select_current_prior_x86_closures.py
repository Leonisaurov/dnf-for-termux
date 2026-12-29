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
            "conversion_key": key, "deb_size": 100}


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

    def test_fails_if_verified_cache_key_cannot_be_rebound(self) -> None:
        inventory = {"arch": "x86_64", "verified_prior_conversion_keys": ["missing"],
                     "root_closures": []}
        previous = {"arch": "x86_64", "root_closures": []}
        with self.assertRaisesRegex(ValueError, "verified cache keys are absent"):
            SELECTOR.select(inventory, previous)
