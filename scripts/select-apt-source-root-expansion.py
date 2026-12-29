#!/usr/bin/env python3
"""Append a bounded deterministic set of eligible source-package roots."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def expand(base: dict, inventory: dict, target_new_conversions: int,
           max_new_deb_bytes: int, max_single_deb_bytes: int,
           max_root_additions: int, required_roots: list[str] | None = None) -> tuple[dict, dict]:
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

    candidates = sorted(
        inventory.get("root_closures", []),
        key=lambda row: (
            row.get("root", {}).get("source", ""),
            row.get("root", {}).get("name", ""),
            row.get("root", {}).get("version", ""),
            row.get("root", {}).get("conversion_key", ""),
        ),
    )
    added: list[dict] = []
    selected_names: list[dict] = []
    total_new_bytes = 0
    too_large_roots = 0
    byte_budget_skips = 0
    duplicate_roots = 0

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
        delta_bytes = sum(package["deb_size"] for package in delta.values())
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
            "new_unique_conversion_count": len(delta),
            "new_deb_bytes": delta_bytes,
            "required": True,
        })
        required_report.append(selector)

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
        new_packages: dict[str, dict] = {}
        for package in packages:
            key = package.get("conversion_key")
            size = package.get("deb_size")
            if not isinstance(key, str) or not isinstance(size, int) or size < 0:
                raise ValueError("inventory package identity has invalid key or size")
            if size > max_single_deb_bytes:
                new_packages[key] = package
        if new_packages:
            too_large_roots += 1
            continue

        delta = {
            package["conversion_key"]: package
            for package in packages if package["conversion_key"] not in selected_keys
        }
        if not delta:
            continue
        delta_bytes = sum(package["deb_size"] for package in delta.values())
        if total_new_bytes + delta_bytes > max_new_deb_bytes:
            byte_budget_skips += 1
            continue
        if len(added) >= max_root_additions:
            break

        added.append(closure)
        root_keys.add(root_key)
        selected_keys.update(delta)
        total_new_bytes += delta_bytes
        selected_names.append({
            "source": root["source"], "name": root["name"],
            "version": root["version"], "architecture": root["architecture"],
            "root_conversion_key": root_key,
            "new_unique_conversion_count": len(delta),
            "new_deb_bytes": delta_bytes,
            "required": False,
        })
        if len(selected_keys) - len({
            package.get("conversion_key")
            for row in rows for package in row.get("package_identities", [])
        }) >= target_new_conversions:
            break

    base_keys = {
        package.get("conversion_key")
        for row in rows for package in row.get("package_identities", [])
    }
    new_unique = len(selected_keys - base_keys)
    if new_unique < target_new_conversions:
        raise ValueError(
            f"bounded root selection reached only {new_unique}/{target_new_conversions} "
            f"new identities ({total_new_bytes} bytes, {len(added)} roots; "
            f"skipped oversized roots={too_large_roots}, byte-budget roots={byte_budget_skips})"
        )

    result = dict(base)
    result["root_closures"] = rows + added
    report = {
        "schema": 1, "architecture": "x86_64",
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
    }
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
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result, report = expand(
        json.loads(args.base.read_text()), json.loads(args.inventory.read_text()),
        args.target_new_conversions, args.max_new_deb_bytes,
        args.max_single_deb_bytes, args.max_root_additions, args.required_root,
    )
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "selected_roots"},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
