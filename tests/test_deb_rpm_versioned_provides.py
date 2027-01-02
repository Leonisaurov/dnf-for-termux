import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
APT_SPEC = importlib.util.spec_from_file_location(
    "termux_apt_to_rpm_versioned_provides", ROOT / "scripts/termux-apt-to-rpm.py"
)
APT = importlib.util.module_from_spec(APT_SPEC)
sys.modules[APT_SPEC.name] = APT
APT_SPEC.loader.exec_module(APT)


def package(name, version, *, depends="", provides="", pre_depends=""):
    return {
        "Package": name,
        "Version": version,
        "Architecture": "aarch64",
        "Depends": depends,
        "Pre-Depends": pre_depends,
        "Provides": provides,
    }


class VersionedProvidesSemanticsTests(unittest.TestCase):
    def test_dependency_uses_virtual_provided_version_not_provider_nevra(self):
        # Debian checks virtual-api's declared version (2.1-1) for this
        # dependency. The concrete provider's own version is independent.
        consumer = package("consumer", "1.0-1", depends="virtual-api (>= 2.0-1)")
        provider = package("concrete-provider", "1.0-1", provides="virtual-api (= 2.1-1)")
        selected = APT.resolve_closure(
            {"consumer": consumer, "concrete-provider": provider}, ["consumer"]
        )
        self.assertEqual(set(selected), {"consumer", "concrete-provider"})

    def test_provider_nevra_does_not_rescue_too_old_virtual_provide(self):
        consumer = package("consumer", "1.0-1", depends="virtual-api (>= 2.0-1)")
        provider = package("concrete-provider", "9.0-1", provides="virtual-api (= 1.9-1)")
        with self.assertRaisesRegex(APT.ConversionError, "cannot resolve Depends"):
            APT.resolve_closure(
                {"consumer": consumer, "concrete-provider": provider}, ["consumer"]
            )

    def test_unversioned_and_versioned_provides_have_distinct_contracts(self):
        unversioned_consumer = package("consumer", "1.0-1", depends="virtual-api")
        unversioned_provider = package("provider", "9.0-1", provides="virtual-api")
        selected = APT.resolve_closure(
            {"consumer": unversioned_consumer, "provider": unversioned_provider}, ["consumer"]
        )
        self.assertEqual(set(selected), {"consumer", "provider"})

        versioned_consumer = package("consumer", "1.0-1", depends="virtual-api (>= 2.0-1)")
        with self.assertRaisesRegex(APT.ConversionError, "cannot resolve Depends"):
            APT.resolve_closure(
                {"consumer": versioned_consumer, "provider": unversioned_provider}, ["consumer"]
            )

        unversioned_consumer = package("consumer", "1.0-1", depends="virtual-api")
        versioned_provider = package("provider", "0.1-1", provides="virtual-api (= 2.1-1)")
        selected = APT.resolve_closure(
            {"consumer": unversioned_consumer, "provider": versioned_provider}, ["consumer"]
        )
        self.assertEqual(set(selected), {"consumer", "provider"})

    def test_satisfying_exact_package_wins_over_alternative_virtual_provider(self):
        consumer = package("consumer", "1.0-1", depends="exact-api | virtual-api (= 2.0-1)")
        exact = package("exact-api", "1.0-1")
        provider = package("concrete-provider", "0.1-1", provides="virtual-api (= 2.0-1)")
        selected = APT.resolve_closure(
            {"consumer": consumer, "exact-api": exact, "concrete-provider": provider}, ["consumer"]
        )
        self.assertEqual(set(selected), {"consumer", "exact-api"})

    def test_tilde_epoch_and_revision_order_use_dpkg_and_preserve_evr_parts(self):
        self.assertTrue(APT.debian_version_matches("1.0~rc1-1", "<<", "1.0-1"))
        self.assertTrue(APT.debian_version_matches("1.0-1~bpo1", "<<", "1.0-1"))
        self.assertTrue(APT.debian_version_matches("1:1.0-1", ">>", "0:99.0-9"))
        self.assertTrue(APT.debian_version_matches("1.0-2", ">>", "1.0-1"))
        self.assertEqual(APT.rpm_version("2:1.0-rc1-3"), ("2", "1.0^rc1", "3"))
        self.assertEqual(APT.rpm_version("1.0-1~bpo1"), ("0", "1.0", "1~bpo1"))

    def test_debian_epoch_is_emitted_and_upstream_hyphen_is_preserved_as_evr(self):
        self.assertEqual(APT.rpm_version("3:1.2-pre1-4"), ("3", "1.2^pre1", "4"))
        self.assertEqual(
            APT.rpm_relation_groups("api (>= 3:1.2-pre1-4)", "Depends", "x86_64"),
            ["api >= 3:1.2^pre1-4"],
        )

    def test_provider_declared_epoch_is_compared_as_debian_version(self):
        consumer = package("consumer", "1.0-1", depends="virtual-api (>= 1:1.0-1)")
        provider = package("concrete-provider", "0.1-1", provides="virtual-api (= 1:1.2-1)")
        selected = APT.resolve_closure(
            {"consumer": consumer, "concrete-provider": provider}, ["consumer"]
        )
        self.assertIn("concrete-provider", selected)

    def test_pre_depends_uses_same_virtual_version_rule(self):
        consumer = package("consumer", "1.0-1", pre_depends="virtual-api (= 3.0-1)")
        provider = package("concrete-provider", "0.1-1", provides="virtual-api (= 3.0-1)")
        selected = APT.resolve_closure(
            {"consumer": consumer, "concrete-provider": provider}, ["consumer"]
        )
        self.assertIn("concrete-provider", selected)

    def test_versioned_provides_keeps_epoch_in_rpm_metadata_relation(self):
        self.assertEqual(
            APT.rpm_relation_groups("virtual-api (>= 1:2.0-1)", "Depends", "aarch64"),
            ["virtual-api >= 1:2.0-1"],
        )

    def test_or_alternatives_are_preserved_as_rpm_rich_dependency(self):
        self.assertEqual(
            APT.rpm_relation_groups("alpha (>= 1.0-1) | beta", "Depends", "aarch64"),
            ["(alpha >= 1.0-1 or beta)"],
        )

    def test_native_and_matching_arch_qualifiers_are_target_local(self):
        self.assertEqual(
            APT.rpm_relation_groups("libfoo:native", "Depends", "aarch64"), ["libfoo"]
        )
        self.assertEqual(
            APT.rpm_relation_groups("libfoo:arm64", "Pre-Depends", "aarch64"), ["libfoo"]
        )
        self.assertEqual(
            APT.rpm_relation_groups("libfoo:amd64", "Depends", "x86_64"), ["libfoo"]
        )

    def test_any_and_nonmatching_arch_qualifiers_fail_closed(self):
        with self.assertRaisesRegex(APT.ConversionError, "Multi-Arch validation"):
            APT.rpm_relation_groups("libfoo:any", "Depends", "aarch64")
        with self.assertRaisesRegex(APT.ConversionError, "not validated for aarch64"):
            APT.rpm_relation_groups("libfoo:amd64", "Depends", "aarch64")

    def test_debian_architecture_restrictions_use_target_aliases(self):
        self.assertTrue(APT.relation_applies("libfoo [amd64]", "x86_64"))
        self.assertTrue(APT.relation_applies("libfoo [arm64]", "aarch64"))
        self.assertFalse(APT.relation_applies("libfoo [amd64]", "aarch64"))

    def test_excluded_architecture_relation_is_skipped_and_alternative_is_used(self):
        consumer = package("consumer", "1.0-1", depends="missing [amd64] | arm-api")
        provider = package("arm-api", "1.0-1")
        selected = APT.resolve_closure({"consumer": consumer, "arm-api": provider}, ["consumer"])
        self.assertEqual(set(selected), {"consumer", "arm-api"})
        excluded_only = package("excluded-only", "1.0-1", depends="missing [amd64]")
        self.assertEqual(set(APT.resolve_closure({"excluded-only": excluded_only}, ["excluded-only"])),
                         {"excluded-only"})

    def test_negated_architecture_restrictions_are_not_silently_dropped(self):
        applicable = package("applicable", "1.0-1", depends="missing [!amd64]")
        with self.assertRaisesRegex(APT.ConversionError, "cannot resolve Depends"):
            APT.resolve_closure({"applicable": applicable}, ["applicable"])
        excluded = package("excluded", "1.0-1", depends="missing [!arm64]")
        self.assertEqual(set(APT.resolve_closure({"excluded": excluded}, ["excluded"])), {"excluded"})

    def test_wildcard_architectures_and_build_profiles_fail_closed(self):
        with self.assertRaisesRegex(APT.ConversionError, "wildcard architecture"):
            APT.rpm_relation_groups("libfoo [linux-any]", "Depends", "aarch64")
        with self.assertRaisesRegex(APT.ConversionError, "build-profile"):
            APT.rpm_relation_groups("libfoo <!nocheck>", "Depends", "aarch64")

    def test_replaces_is_rejected_instead_of_becoming_obsoletes(self):
        with self.assertRaisesRegex(APT.ConversionError, "Replaces cannot be represented safely"):
            APT.rpm_control_relations({"Replaces": "old-package (<< 2.0-1)"}, "aarch64")

    def test_non_applicable_replaces_architecture_restriction_is_ignored(self):
        self.assertEqual(APT.rpm_control_relations({"Replaces": "old-package [amd64]"}, "aarch64"), [])
        with self.assertRaisesRegex(APT.ConversionError, "Replaces cannot be represented safely"):
            APT.rpm_control_relations({"Replaces": "old-package [!amd64]"}, "aarch64")

    def test_conflicts_and_breaks_are_explicitly_rendered_as_conflicts(self):
        self.assertEqual(
            APT.rpm_control_relations(
                {"Conflicts": "bad-package (<< 1.0-1)", "Breaks": "old-package (<< 2.0-1)"},
                "aarch64",
            ),
            [("Conflicts:", "bad-package < 1.0-1"),
             ("Conflicts:", "old-package < 2.0-1")],
        )


if __name__ == "__main__":
    unittest.main()
