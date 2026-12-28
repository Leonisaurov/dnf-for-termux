#!/usr/bin/env python3
"""Fail closed when project ELFs import fmt symbols absent from bundled libfmt."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys


FMT_SYMBOL = re.compile(r"^_ZN3fmt3v[0-9]+")


class AbiError(RuntimeError):
    pass


def parse_nm_symbols(output: str) -> set[str]:
    """Return defined/undefined symbol names from GNU or LLVM nm output."""
    symbols: set[str] = set()
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        name = fields[-1].split("@", 1)[0]
        if name and name != "U":
            symbols.add(name)
    return symbols


def fmt_imports(symbols: set[str]) -> set[str]:
    return {symbol for symbol in symbols if FMT_SYMBOL.match(symbol)}


def unresolved_fmt(imports: set[str], exports: set[str]) -> set[str]:
    return fmt_imports(imports) - fmt_imports(exports)


def command_output(argv: list[str]) -> str:
    result = subprocess.run(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise AbiError(f"{argv[0]} failed ({result.returncode}): {detail}")
    return result.stdout


def soname(path: Path) -> str:
    output = command_output(["readelf", "-d", str(path)])
    match = re.search(r"\(SONAME\).*\[([^]]+)\]", output)
    if not match:
        raise AbiError(f"fmt provider has no DT_SONAME: {path}")
    return match.group(1)


def verify(prefix: Path) -> None:
    provider = prefix / "lib/libfmt.so"
    if not provider.is_file():
        raise AbiError(f"missing fmt provider: {provider}")
    actual_soname = soname(provider)
    if actual_soname != "libfmt.so":
        raise AbiError(f"unexpected fmt SONAME {actual_soname!r}; expected 'libfmt.so'")

    consumers = [prefix / "bin/dnf5"]
    consumers.extend(sorted((prefix / "lib").glob("libdnf5*.so*")))
    consumers = [path for path in consumers if path.is_file()]
    if not consumers or not (prefix / "bin/dnf5").is_file():
        raise AbiError("bootstrap is missing dnf5 or its libdnf5 shared libraries")

    provider_exports = parse_nm_symbols(
        command_output(["nm", "-D", "--defined-only", str(provider)])
    )
    all_imports = 0
    failures: list[str] = []
    for consumer in consumers:
        imports = parse_nm_symbols(
            command_output(["nm", "-D", "--undefined-only", str(consumer)])
        )
        required = fmt_imports(imports)
        if not required:
            continue
        all_imports += len(required)
        dynamic = command_output(["readelf", "-d", str(consumer)])
        if "Shared library: [libfmt.so]" not in dynamic:
            failures.append(f"{consumer.name}: fmt imports but no DT_NEEDED libfmt.so")
        for symbol in sorted(unresolved_fmt(required, provider_exports)):
            demangled = subprocess.run(
                ["c++filt", symbol], text=True, stdout=subprocess.PIPE, check=True
            ).stdout.strip()
            failures.append(f"{consumer.name}: missing {symbol} ({demangled})")

    if all_imports == 0:
        raise AbiError("no dynamic fmt imports found in dnf5/libdnf5; refusing to skip ABI check")
    if failures:
        raise AbiError(
            f"bundled {provider.name} (SONAME {actual_soname}) cannot satisfy project fmt imports:\n  "
            + "\n  ".join(failures)
        )
    print(f"Verified {all_imports} dnf5/libdnf5 fmt imports against {provider} ({actual_soname})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path, help="extracted Termux usr prefix")
    args = parser.parse_args()
    try:
        verify(args.prefix)
    except (AbiError, OSError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
