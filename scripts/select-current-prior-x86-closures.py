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
    source_identity_roots: list[str] = []
    cache_backed_roots: list[str] = []

    def package_identity(row: dict) -> tuple[str, str, str, str, str]:
        return (row.get("source", ""), row.get("name", ""), row.get("version", ""),
                row.get("architecture", ""), row.get("sha256", row.get("deb_sha256", "")))

    for old in previous.get("root_closures", []):
        root = old.get("root", {})
        label = f"{root.get('source')}/{root.get('name')}/{root.get('version')}/{root.get('architecture')}"
        matches = current_by_name.get((root.get("source", ""), root.get("name", "")), [])
        cache_match = [row for row in matches if row.get("root", {}).get("conversion_key") in verified]
        if len(cache_match) > 1:
            raise ValueError(f"ambiguous current cached closure for {label}")
        if cache_match:
            current.append(cache_match[0])
            source_identity_roots.append(label)
            cache_backed_roots.append(label)
        else:
            exact_source_match = [row for row in matches
                                  if package_identity(row.get("root", {})) == package_identity(root)]
            if len(exact_source_match) > 1:
                raise ValueError(f"ambiguous current signed source closure for {label}")
            if exact_source_match:
                # Re-resolve the same signed source identity under today's
                # converter, but do not imply the historical RPM is reusable.
                current.append(exact_source_match[0])
                source_identity_roots.append(label)
            else:
                stale_roots.append(label)

    included = {package.get("conversion_key") for row in current
                for package in row.get("package_identities", [])}
    missing = verified - included
    prior_by_key = {package.get("conversion_key"): package
                    for row in previous.get("root_closures", [])
                    for package in row.get("package_identities", [])}
    planner_status = {}
    for group in ("blocked", "deferred"):
        for row in inventory.get(group, []):
            planner_status[(row.get("source"), row.get("name"), row.get("version"))] = {
                "group": group, "reason": row.get("reason"), "detail": row.get("detail", "")}
    unbound = []
    for key in sorted(missing):
        package = prior_by_key.get(key)
        if package is None:
            raise ValueError("verified cache key is absent from the exact prior signed closures")
        status = planner_status.get((package.get("source"), package.get("name"), package.get("version")),
                                    {"group": "no-current-closure", "reason": "not-root-resolvable"})
        unbound.append({**package, "current_planner_status": status})
    # A cache hit is active only when today's signed index planner can produce
    # a current closure for it. Keep other byte-matched rows historical.
    active_verified = verified - missing
    result = {**inventory, "root_closures": current,
              "verified_prior_conversion_keys": sorted(active_verified)}
    report = {"schema": 1, "arch": "x86_64", "prior_root_closures": len(previous.get("root_closures", [])),
              "current_verified_root_closures": len(current),
              "current_source_identity_roots": len(source_identity_roots),
              "current_exact_converter_cache_roots": len(cache_backed_roots),
              "current_source_roots_requiring_rebuild": len(source_identity_roots) - len(cache_backed_roots),
              "stale_or_changed_root_closures": len(stale_roots), "stale_root_names": stale_roots,
              "verified_cached_keys": len(verified), "active_verified_cached_keys": len(active_verified),
              "historical_only_cached_keys": len(unbound),
              "historical_only_cached_packages": unbound, "current_closure_keys": len(included)}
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
