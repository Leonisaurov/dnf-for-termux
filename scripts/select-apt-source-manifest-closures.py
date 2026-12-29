#!/usr/bin/env python3
"""Select current signed dependency closures matching an immutable RPM manifest."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def select(manifest: dict, inventory: dict) -> tuple[dict, dict]:
    if manifest.get("arch") != inventory.get("arch"):
        raise ValueError("legacy manifest and current inventory architectures differ")
    packages = manifest.get("packages")
    if not isinstance(packages, list) or manifest.get("package_count") != len(packages):
        raise ValueError("legacy manifest package count is invalid")
    expected = {}
    for row in packages:
        key = (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])
        if key in expected:
            raise ValueError(f"duplicate immutable manifest identity: {key}")
        expected[key] = row

    by_identity = {}
    for closure in inventory.get("root_closures", []):
        root = closure.get("root", {})
        identity = (root.get("source"), root.get("name"), root.get("version"),
                    root.get("architecture"), root.get("sha256"))
        if identity in by_identity:
            raise ValueError(f"duplicate current root closure identity: {identity}")
        by_identity[identity] = closure

    matched = []
    missing = []
    for key in sorted(expected):
        closure = by_identity.get(key)
        if closure is None:
            missing.append({"source": key[0], "name": key[1], "version": key[2],
                            "architecture": key[3], "deb_sha256": key[4],
                            "reason": "exact-current-signed-root-closure-unavailable"})
        elif closure.get("deferred"):
            missing.append({"source": key[0], "name": key[1], "version": key[2],
                            "architecture": key[3], "deb_sha256": key[4],
                            "reason": "current-root-closure-deferred"})
        else:
            matched.append(closure)
    selected = dict(inventory)
    selected["root_closures"] = matched
    selected["deferred"] = []
    report = {"schema": 1, "arch": inventory["arch"], "expected_identity_count": len(expected),
              "matched_root_count": len(matched), "missing_identity_count": len(missing),
              "matched_conversion_keys": sorted(row["root"]["conversion_key"] for row in matched),
              "missing": missing,
              "selected_unique_conversion_count": len({item["conversion_key"] for row in matched
                  for item in row.get("package_identities", [])})}
    return selected, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--selected-inventory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        selected, report = select(json.loads(args.manifest.read_text()),
                                  json.loads(args.inventory.read_text()))
    except (KeyError, TypeError, ValueError) as error:
        raise SystemExit(str(error)) from error
    args.selected_inventory.parent.mkdir(parents=True, exist_ok=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.selected_inventory.write_text(json.dumps(selected, indent=2, sort_keys=True) + "\n")
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))
    return 1 if report["missing_identity_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
