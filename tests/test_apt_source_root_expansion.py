from __future__ import annotations

import unittest
import importlib.machinery
from pathlib import Path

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
        with self.assertRaisesRegex(ValueError, "bounded root selection reached only 0/1"):
            expand(base, candidates, 1, 500, 256, 10)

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


if __name__ == "__main__":
    unittest.main()
