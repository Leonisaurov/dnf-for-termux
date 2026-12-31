#!/usr/bin/env python3
"""Fail closed on scriptlet failures or command lookup errors in DNF logs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

BAD = re.compile(
    r"(?:\b[1-9][0-9]*\s+scripts?\s+failed\b|command not found|"
    r"\bnot found\b|No such file or directory|"
    r"Exception: cannot get content of [^\r\n]+ from RPM:)",
    re.IGNORECASE,
)


def check(paths: list[Path]) -> list[str]:
    findings: list[str] = []
    for path in paths:
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if BAD.search(line):
                findings.append(f"{path}:{number}: {line}")
    return findings


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check-rpm-transaction-logs.py LOG...", file=sys.stderr)
        return 2
    findings = check([Path(arg) for arg in argv])
    if findings:
        print("\n".join(findings), file=sys.stderr)
        return 1
    print(f"PASS: scanned {len(argv)} DNF transaction logs; no scriptlet failure or missing command.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
