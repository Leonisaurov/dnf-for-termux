#!/usr/bin/env python3
"""Append a bounded deterministic set of eligible source-package roots."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path


class RootExpansionShortfall(ValueError):
    def __init__(self, message: str, result: dict, report: dict):
        super().__init__(message)
        self.result = result
        self.report = report


def expand(base: dict, inventory: dict, target_new_conversions: int,
           max_new_deb_bytes: int, max_single_deb_bytes: int,
           max_root_additions: int, required_roots: list[str] | None = None,
           excluded_packages: list[dict] | None = None) -> tuple[dict, dict]:
    if base.get("arch") != "x86_64" or inventory.get("arch") != "x86_64":
        raise ValueError("root expansion requires x86_64 base and inventory")
    if target_new_conversions < 1 or max_new_deb_bytes < 1 or max_single_deb_bytes < 1:
        raise ValueError("root expansion budgets must be positive")
    if max_root_additions < 1:
        raise ValueError("root expansion root limit must be positive")

    rows = list(base.get("root_closures", []))
    if not rows:
        raise ValueError("base inventory has no selected root closures")
    root_keys = {row.get("root", {}).get("conversion_key") for row in rows}
    if None in root_keys or len(root_keys) != len(rows):
        raise ValueError("base roots are malformed or duplicated")
    selected_keys = {
        package.get("conversion_key")
        for row in rows for package in row.get("package_identities", [])
    }
    if None in selected_keys:
        raise ValueError("base closure has a package without conversion identity")

    excluded_rows = excluded_packages or []
    excluded_keys = set()
    for item in excluded_rows:
        fields = (item.get("source"), item.get("name"), item.get("version"),
                  item.get("architecture"), item.get("sha256"))
        if any(not isinstance(value, str) or not value for value in fields):
            raise ValueError("tranche exclusion is missing an exact signed source identity")
        excluded_keys.add(fields)
    indexed_keys = {
        (package.get("source"), package.get("name"), package.get("version"),
         package.get("architecture"), package.get("sha256"))
        for closure in inventory.get("root_closures", [])
        for package in closure.get("package_identities", [])
    }
    stale_excluded_keys = excluded_keys - indexed_keys
    stale_excluded_rows = [item for item in excluded_rows if (
        item["source"], item["name"], item["version"], item["architecture"], item["sha256"]
    ) in stale_excluded_keys]
    base_identity_keys = {
        (package.get("source"), package.get("name"), package.get("version"),
         package.get("architecture"), package.get("sha256"))
        for row in rows for package in row.get("package_identities", [])
    }
    if base_identity_keys & excluded_keys:
        raise ValueError("tranche exclusion overlaps a previously qualified baseline closure")
    all_candidates = inventory.get("root_closures", [])
    candidates = sorted(
        [row for row in all_candidates if not any(
            (package.get("source"), package.get("name"), package.get("version"),
             package.get("architecture"), package.get("sha256")) in excluded_keys
            for package in row.get("package_identities", []))],
        key=lambda row: (
            row.get("root", {}).get("source", ""),
            row.get("root", {}).get("name", ""),
            row.get("root", {}).get("version", ""),
            row.get("root", {}).get("conversion_key", ""),
        ),
    )
    added: list[dict] = []
    selected_names: list[dict] = []
    too_large_roots = 0
    byte_budget_skips = 0
    duplicate_roots = 0

    eligible: list[dict] = []
    budget_skipped_root_keys: set[str] = set()
    for closure in candidates:
        root = closure.get("root", {})
        root_key = root.get("conversion_key")
        packages = closure.get("package_identities")
        if not isinstance(root_key, str) or not isinstance(packages, list) or not packages:
            raise ValueError("inventory has a malformed root closure")
        if root_key in root_keys:
            duplicate_roots += 1
            continue
        if root.get("architecture") not in {"x86_64", "all"}:
            continue
        if any(package.get("architecture") not in {"x86_64", "all"}
               for package in packages):
            continue
        for package in packages:
            key = package.get("conversion_key")
            size = package.get("deb_size")
            if not isinstance(key, str) or not isinstance(size, int) or size < 0:
                raise ValueError("inventory package identity has invalid key or size")
            if size > max_single_deb_bytes:
                too_large_roots += 1
                break
        else:
            eligible.append(closure)

    # Count growth against verified, byte-matched cache identities.  Current
    # baseline closures may also contain dependencies newly required by today's
    # signed indexes; those are scheduled by this same output and must count as
    # new work even though they sit under a previously cached root.
    verified_prior = inventory.get("verified_prior_conversion_keys")
    if verified_prior is None:
        base_keys = {
            package.get("conversion_key")
            for row in rows for package in row.get("package_identities", [])
        }
    else:
        base_keys = set(verified_prior)
    base_packages = {
        package["conversion_key"]: package
        for row in rows for package in row.get("package_identities", [])
    }
    total_new_bytes = sum(
        int(package.get("deb_size", 0)) for key, package in base_packages.items()
        if key not in base_keys
    )
    if total_new_bytes > max_new_deb_bytes:
        raise ValueError("current baseline closures exceed the exact selected DEB byte budget")

    candidates_by_selector: dict[str, list[dict]] = {}
    for closure in candidates:
        root = closure.get("root", {})
        if root.get("source") and root.get("name"):
            candidates_by_selector.setdefault(f"{root['source']}/{root['name']}", []).append(closure)
    required_report: list[str] = []
    for selector in required_roots or []:
        matches = candidates_by_selector.get(selector, [])
        if len(matches) != 1:
            raise ValueError(f"required root does not resolve uniquely in signed inventory: {selector}")
        closure = matches[0]
        if any((package.get("source"), package.get("name"), package.get("version"),
                package.get("architecture"), package.get("sha256")) in excluded_keys
               for package in closure.get("package_identities", [])):
            raise ValueError(f"required root intersects an exact tranche conflict exclusion: {selector}")
        root = closure["root"]
        root_key = root["conversion_key"]
        if root_key in root_keys:
            required_report.append(selector)
            continue
        packages = closure["package_identities"]
        if root.get("architecture") not in {"x86_64", "all"} or any(
                package.get("architecture") not in {"x86_64", "all"}
                for package in packages):
            raise ValueError(f"required root has an incompatible architecture: {selector}")
        if any(package.get("deb_size", 0) > max_single_deb_bytes for package in packages):
            raise ValueError(f"required root exceeds the exact single-DEB cap: {selector}")
        delta = {package["conversion_key"]: package for package in packages
                 if package["conversion_key"] not in selected_keys}
        new_delta = {key: package for key, package in delta.items() if key not in base_keys}
        delta_bytes = sum(package["deb_size"] for package in new_delta.values())
        if total_new_bytes + delta_bytes > max_new_deb_bytes:
            raise ValueError(f"required root exceeds the selected DEB byte budget: {selector}")
        if len(added) >= max_root_additions:
            raise ValueError("required roots exceed the root-addition limit")
        added.append(closure)
        root_keys.add(root_key)
        selected_keys.update(delta)
        total_new_bytes += delta_bytes
        selected_names.append({
            "source": root["source"], "name": root["name"],
            "version": root["version"], "architecture": root["architecture"],
            "root_conversion_key": root_key,
            "new_unique_conversion_count": len(new_delta),
            "new_deb_bytes": delta_bytes,
            "required": True,
        })
        required_report.append(selector)
    while eligible and len(added) < max_root_additions and len(selected_keys - base_keys) < target_new_conversions:
        ranked = []
        for closure in eligible:
            root = closure["root"]
            root_key = root["conversion_key"]
            if root_key in root_keys:
                continue
            delta = {package["conversion_key"]: package for package in closure["package_identities"]
                     if package["conversion_key"] not in selected_keys}
            if not delta:
                continue
            new_delta = {key: package for key, package in delta.items() if key not in base_keys}
            delta_bytes = sum(package["deb_size"] for package in new_delta.values())
            if total_new_bytes + delta_bytes > max_new_deb_bytes:
                budget_skipped_root_keys.add(root_key)
                continue
            if not new_delta:
                continue
            # Prefer the most new conversion identities per marginal signed-DEB byte;
            # tie-break by byte cost, then the exact signed root identity.
            ratio = Fraction(len(new_delta), max(delta_bytes, 1))
            tie = (root["source"], root["name"], root["version"], root_key)
            ranked.append((-ratio, delta_bytes, tie, closure, delta))
        if not ranked:
            break
        _, delta_bytes, _, closure, delta = min(ranked, key=lambda item: item[:3])
        new_delta = {key: package for key, package in delta.items() if key not in base_keys}
        root = closure["root"]
        root_key = root["conversion_key"]
        added.append(closure)
        root_keys.add(root_key)
        selected_keys.update(delta)
        total_new_bytes += delta_bytes
        eligible = [row for row in eligible if row["root"]["conversion_key"] != root_key]
        selected_names.append({
            "source": root["source"], "name": root["name"],
            "version": root["version"], "architecture": root["architecture"],
            "root_conversion_key": root_key,
            "new_unique_conversion_count": len(new_delta),
            "new_deb_bytes": delta_bytes,
            "required": False,
        })
    byte_budget_skips = len(budget_skipped_root_keys)

    new_unique = len(selected_keys - base_keys)
    # Carry current source snapshots, caps, deferred/blocked records, and verified
    # cache keys forward from the authenticated inventory. The prior closure file
    # is used only as the exact selected-root/key baseline.
    result = dict(inventory)
    result["root_closures"] = rows + added
    result["tranche_exclusions"] = excluded_rows
    result["stale_tranche_exclusions"] = stale_excluded_rows
    report = {
        "schema": 1, "architecture": "x86_64",
        "target_new_conversion_count": target_new_conversions,
        "target_met": new_unique >= target_new_conversions,
        "base_root_count": len(rows), "added_root_count": len(added),
        "selected_root_count": len(rows) + len(added),
        "base_unique_conversion_count": len(base_keys),
        "new_unique_conversion_count": new_unique,
        "selected_unique_conversion_count": len(selected_keys),
        "new_deb_bytes": total_new_bytes,
        "max_single_deb_bytes": max_single_deb_bytes,
        "max_new_deb_bytes": max_new_deb_bytes,
        "max_root_additions": max_root_additions,
        "skipped_oversized_root_count": too_large_roots,
        "skipped_byte_budget_root_count": byte_budget_skips,
        "duplicate_root_count": duplicate_roots,
        "required_roots": required_report,
        "selected_roots": selected_names,
        "excluded_package_identities": excluded_rows,
        "excluded_candidate_root_count": len(all_candidates) - len(candidates),
        "stale_excluded_package_identities": stale_excluded_rows,
    }
    if new_unique < target_new_conversions:
        raise RootExpansionShortfall(
            f"bounded root selection reached only {new_unique}/{target_new_conversions} "
            f"new identities ({total_new_bytes} bytes, {len(added)} roots; "
            f"skipped oversized roots={too_large_roots}, byte-budget roots={byte_budget_skips})",
            result, report)
    return result, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--target-new-conversions", type=int, default=200)
    parser.add_argument("--max-new-deb-bytes", type=int, default=64 * 1024 * 1024)
    parser.add_argument("--max-single-deb-bytes", type=int, default=32 * 1024 * 1024)
    parser.add_argument("--max-root-additions", type=int, default=300)
    parser.add_argument("--required-root", action="append", default=[])
    parser.add_argument("--exclusions", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        result, report = expand(
            json.loads(args.base.read_text()), json.loads(args.inventory.read_text()),
            args.target_new_conversions, args.max_new_deb_bytes,
            args.max_single_deb_bytes, args.max_root_additions, args.required_root,
            (json.loads(args.exclusions.read_text()).get("packages", [])
             if args.exclusions else None),
        )
    except RootExpansionShortfall as error:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(error.result, indent=2, sort_keys=True) + "\n")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(error.report, indent=2, sort_keys=True) + "\n")
        print(json.dumps({key: value for key, value in error.report.items()
                          if key != "selected_roots"}, sort_keys=True))
        raise SystemExit(str(error))
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "selected_roots"},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
