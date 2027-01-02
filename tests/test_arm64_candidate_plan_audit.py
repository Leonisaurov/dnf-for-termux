import unittest

from scripts.audit_arm64_candidate_plans import missing_providers


class Arm64CandidatePlanAuditTests(unittest.TestCase):
    def test_missing_simple_dependency_preserves_exact_requirement(self):
        rows = missing_providers(
            "nothing provides m4 needed by flex-2.7.31-0.aarch64 from termux-main\n",
            {"flex", "m4"},
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["requirement"], "m4")
        self.assertTrue(rows[0]["provider_name_present_as_exact_package_name_in_signed_union"])

    def test_missing_versioned_provider_preserves_operator_and_version(self):
        rows = missing_providers(
            "  - nothing provides libfoo.so.4()(64bit) >= 4.2 needed by app-1-0.aarch64\n",
            {"app", "libfoo"},
        )
        self.assertEqual(rows[0]["requirement"], "libfoo.so.4()(64bit) >= 4.2")
        self.assertFalse(rows[0]["provider_name_present_as_exact_package_name_in_signed_union"])

    def test_missing_rich_alternative_is_not_truncated(self):
        rows = missing_providers(
            "  - nothing provides (quickjs-ng or quickjs) needed by edbrowse-3.8.19-1.aarch64\n",
            {"edbrowse"},
        )
        self.assertEqual(rows[0]["requirement"], "(quickjs-ng or quickjs)")
        self.assertIn("DNF found no usable provider", rows[0]["interpretation"])

    def test_no_missing_provider_returns_empty(self):
        self.assertEqual(missing_providers("Repositories loaded.\n", {"fzf"}), [])


if __name__ == "__main__":
    unittest.main()
