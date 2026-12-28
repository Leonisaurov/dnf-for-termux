#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "verify_bootstrap_elf_abi", ROOT / "scripts/verify-bootstrap-elf-abi.py"
)
abi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abi)


def fixture(name):
    return (ROOT / "tests/fixtures/fmt-abi" / name).read_text(encoding="utf-8")


class FmtAbiTests(unittest.TestCase):
    def test_matching_fmt_namespace_resolves_all_imports(self):
        imports = abi.parse_nm_symbols(fixture("consumer-v11.nm"))
        exports = abi.parse_nm_symbols(fixture("provider-v11.nm"))
        self.assertEqual(abi.unresolved_fmt(imports, exports), set())

    def test_fmt12_provider_fails_closed_for_fmt11_imports(self):
        imports = abi.parse_nm_symbols(fixture("consumer-v11.nm"))
        exports = abi.parse_nm_symbols(fixture("provider-v12.nm"))
        self.assertEqual(
            abi.unresolved_fmt(imports, exports),
            {
                "_ZN3fmt3v1112report_errorEPKc",
                "_ZN3fmt3v117vformatENS0_17basic_string_viewIcEENS0_17basic_format_argsINS0_7contextEEE",
            },
        )


if __name__ == "__main__":
    unittest.main()
