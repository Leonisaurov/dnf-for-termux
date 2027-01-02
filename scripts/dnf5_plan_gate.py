#!/usr/bin/env python3
"""Fail-closed classifier for DNF5 --assumeno transaction previews."""
from __future__ import annotations

import re
from typing import NamedTuple
from pathlib import Path


class PlanDecision(NamedTuple):
    accepted: bool
    reason: str


ERROR_MARKERS = (
    "failed to resolve the transaction",
    "nothing provides",
    "conflicting requests",
    "no match for argument",
    "gpg signature verification error",
    "cannot download",
    "error:",
)
UNSAFE_SECTIONS = (
    "removing:", "upgrading:", "downgrading:", "reinstalling:",
    "obsoleting:", "replacing:", "erasing:",
)


def classify_plan(output: str, exit_status: int, *, package: str, arch: str) -> PlanDecision:
    lowered = output.lower()
    for marker in ERROR_MARKERS:
        if marker in lowered:
            return PlanDecision(False, f"solver/error marker: {marker}")
    if exit_status == 0:
        return PlanDecision(False, "--assumeno unexpectedly returned success")
    if "operation aborted by the user." not in lowered:
        return PlanDecision(False, "missing exact expected --assumeno abort")
    if "transaction summary:" not in lowered:
        return PlanDecision(False, "missing transaction summary")
    if any(section in lowered for section in UNSAFE_SECTIONS):
        return PlanDecision(False, "plan contains a removal/replacement action")
    if not re.search(r"^\s*installing:\s*[1-9][0-9]*\s+packages?\s*$", output, re.I | re.M):
        return PlanDecision(False, "missing unambiguous non-empty Installing summary")
    package_rows = [line for line in output.splitlines()
                    if re.match(r"^\s*" + re.escape(package) + r"\s+" + re.escape(arch) + r"\s+", line)]
    if len(package_rows) != 1:
        return PlanDecision(False, "requested package row is missing or ambiguous")
    return PlanDecision(True, "declined install-only transaction contains exact requested package")


def main() -> int:
    import argparse, json
    parser = argparse.ArgumentParser()
    parser.add_argument('--plan', required=True)
    parser.add_argument('--exit-status', required=True, type=int)
    parser.add_argument('--package', required=True)
    parser.add_argument('--arch', required=True)
    args = parser.parse_args()
    decision = classify_plan(Path(args.plan).read_text(errors='replace'), args.exit_status,
                             package=args.package, arch=args.arch)
    print(json.dumps({'accepted': decision.accepted, 'reason': decision.reason}, sort_keys=True))
    return 0 if decision.accepted else 1


if __name__ == '__main__':
    raise SystemExit(main())
