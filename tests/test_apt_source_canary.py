import importlib.machinery
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
canary = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
CONFIG = json.loads((ROOT / "config/termux-apt-sources.json").read_text())


def candidate(source_id, abi, priority, version="1.0", digest="a" * 64):
    return {
        "Package": "shared-name",
        "Version": version,
        "SHA256": digest,
        "_source_id": source_id,
        "_source_abi": abi,
        "_source_priority": priority,
    }


class SourcePolicyTests(unittest.TestCase):
    def test_main_priority_wins_same_abi_dependency_collision(self):
        source = CONFIG["sources"]["termux-x11"]
        picked = canary.choose_dependency(source, "shared-name", [
            candidate("termux-x11", "bionic", 90, "2.0", "b" * 64),
            candidate("termux-main", "bionic", 100, "1.0", "a" * 64),
        ])
        self.assertEqual(picked["_source_id"], "termux-main")

    def test_equal_priority_different_version_or_checksum_fails_closed(self):
        source = dict(CONFIG["sources"]["termux-x11"])
        source["allowed_dependencies"] = ["termux-x11", "termux-root"]
        with self.assertRaisesRegex(canary.CanaryError, "equal-priority"):
            canary.choose_dependency(source, "shared-name", [
                candidate("termux-x11", "bionic", 90, "1.0", "a" * 64),
                candidate("termux-root", "bionic", 90, "2.0", "b" * 64),
            ])

    def test_glibc_dependencies_cannot_resolve_from_bionic_by_default(self):
        source = CONFIG["sources"]["termux-glibc"]
        bionic = candidate("termux-main", "bionic", 100)
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [bionic])

    def test_bionic_dependency_cannot_resolve_from_glibc(self):
        source = CONFIG["sources"]["termux-x11"]
        glibc = candidate("termux-glibc", "glibc", 85)
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [glibc])

    def test_glibc_bionic_crossing_is_limited_to_pinned_allowlist(self):
        source = CONFIG["sources"]["termux-glibc"]
        bash = candidate("termux-main", "bionic", 100)
        bash["Package"] = "bash"
        self.assertEqual(canary.choose_dependency(source, "bash", [bash]), bash)
        not_allowed = candidate("termux-main", "bionic", 100)
        not_allowed["Package"] = "glibc"
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "glibc", [not_allowed])

    def test_dependency_versions_are_not_relaxed(self):
        source = CONFIG["sources"]["termux-x11"]
        main = candidate("termux-main", "bionic", 100, "1.0")
        optional = candidate("termux-x11", "bionic", 90, "2.0", "b" * 64)
        self.assertEqual(
            canary.choose_dependency(source, "shared-name", [main, optional], ">=", "2.0"),
            optional,
        )
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [main], ">=", "2.0")

    def test_source_conflict_report_preserves_versions_and_main_priority(self):
        sources = CONFIG["sources"]
        indexes = {
            "termux-main": [candidate("termux-main", "bionic", 100, "2.0", "b" * 64)],
            "termux-tur": [candidate("termux-tur", "bionic", 70, "1.0", "a" * 64)],
        }
        conflict = canary.source_conflicts(indexes, sources)[0]
        self.assertEqual(conflict["name"], "shared-name")
        self.assertEqual([x["version"] for x in conflict["candidates"]], ["2.0", "1.0"])
        self.assertEqual(conflict["preferred_within_abi"]["bionic"], "termux-main")

    def test_registry_contains_all_current_tur_components_and_no_pacman_inputs(self):
        sources = CONFIG["sources"]
        tur = {sid for sid in sources if sid.startswith("termux-tur")}
        self.assertEqual(tur, {
            "termux-tur", "termux-tur-continuous", "termux-tur-hacking",
            "termux-tur-multilib", "termux-tur-nightly", "termux-tur-on-device",
        })
        self.assertFalse(any(source["format"] == "pacman" for source in sources.values()))

    def test_canary_plan_is_optional_and_dependency_free(self):
        plan = json.loads((ROOT / "config/termux-source-canary.json").read_text())
        self.assertEqual(set(plan["packages"]), {
            "termux-x11", "termux-root", "termux-tur", "termux-glibc",
        })
        self.assertIn("termux-main", plan["inventory_sources"])
        self.assertEqual(CONFIG["sources"]["termux-main"]["priority"], 100)
        self.assertTrue(all(CONFIG["sources"][sid]["priority"] < 100 for sid in plan["packages"]))


if __name__ == "__main__":
    unittest.main()
