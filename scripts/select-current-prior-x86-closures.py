#!/usr/bin/env python3
"""Rebind prior x86 root names to exact current signed closures and cache keys."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def select(inventory: dict, previous: dict) -> tuple[dict, dict]:
    if inventory.get("arch") != "x86_64" or previous.get("arch") != "x86_64":
        raise ValueError("both prior state and current inventory must target x86_64")
    verified = set(inventory.get("verified_prior_conversion_keys", []))
    current_by_name: dict[tuple[str, str], list[dict]] = {}
    for closure in inventory.get("root_closures", []):
        root = closure.get("root", {})
        current_by_name.setdefault((root.get("source", ""), root.get("name", "")), []).append(closure)

    current: list[dict] = []
    stale_roots: list[str] = []
    for old in previous.get("root_closures", []):
        root = old.get("root", {})
        label = f"{root.get('source')}/{root.get('name')}/{root.get('version')}/{root.get('architecture')}"
        matches = current_by_name.get((root.get("source", ""), root.get("name", "")), [])
        cache_match = [row for row in matches if row.get("root", {}).get("conversion_key") in verified]
        if len(cache_match) > 1:
            raise ValueError(f"ambiguous current cached closure for {label}")
        if cache_match:
            current.append(cache_match[0])
        else:
            stale_roots.append(label)

    included = {package.get("conversion_key") for row in current
                for package in row.get("package_identities", [])}
    missing = verified - included
    if missing:
        raise ValueError(f"{len(missing)} current verified cache keys are absent from current prior root closures")
    result = {**inventory, "root_closures": current}
    report = {"schema": 1, "arch": "x86_64", "prior_root_closures": len(previous.get("root_closures", [])),
              "current_verified_root_closures": len(current),
              "stale_or_changed_root_closures": len(stale_roots), "stale_root_names": stale_roots,
              "verified_cached_keys": len(verified), "current_closure_keys": len(included)}
    return result, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result, report = select(json.loads(args.inventory.read_text()), json.loads(args.previous.read_text()))
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
