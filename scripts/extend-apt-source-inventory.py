#!/usr/bin/env python3
"""Append exact current signed-index roots to an already selected inventory."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def extend(base: dict, inventory: dict, root_config: dict) -> tuple[dict, dict]:
    arch = base.get("arch")
    if (arch != "x86_64" or inventory.get("arch") != arch or root_config.get("schema") != 1
            or root_config.get("architecture") != arch):
        raise ValueError("base, current inventory, and root config must target x86_64")
    if base.get("source_snapshots") != inventory.get("source_snapshots"):
        raise ValueError("base selection and current inventory use different signed snapshots")
    selectors = root_config.get("roots")
    if not isinstance(selectors, list) or not selectors:
        raise ValueError("extra root selector list is empty or invalid")
    selector_keys = [(row.get("source"), row.get("name")) for row in selectors]
    if any(not all(isinstance(value, str) and value for value in key) for key in selector_keys):
        raise ValueError("extra root selector is incomplete")
    if len(selector_keys) != len(set(selector_keys)):
        raise ValueError("extra root selector list contains duplicates")

    existing_rows = list(base.get("root_closures", []))
    existing_keys = {row.get("root", {}).get("conversion_key") for row in existing_rows}
    existing_source_names = {
        (row.get("root", {}).get("source"), row.get("root", {}).get("name"))
        for row in existing_rows
    }
    by_selector: dict[tuple[str, str], list[dict]] = {}
    for row in inventory.get("root_closures", []):
        root = row.get("root", {})
        key = (root.get("source"), root.get("name"))
        if key in selector_keys:
            by_selector.setdefault(key, []).append(row)

    appended = []
    for selector in selector_keys:
        if selector in existing_source_names:
            raise ValueError(f"extra root is already selected: {selector[0]}/{selector[1]}")
        matches = by_selector.get(selector, [])
        if len(matches) != 1:
            raise ValueError(f"signed inventory did not produce one exact root closure: "
                             f"{selector[0]}/{selector[1]} ({len(matches)} matches)")
        row = matches[0]
        root = row.get("root", {})
        if row.get("deferred"):
            raise ValueError(f"extra root closure is deferred: {selector[0]}/{selector[1]}")
        if root.get("architecture") not in ("x86_64", "all"):
            raise ValueError(f"extra root has incompatible architecture: {selector[0]}/{selector[1]}")
        key = root.get("conversion_key")
        if not isinstance(key, str) or key in existing_keys:
            raise ValueError(f"extra root does not add a distinct exact package identity: "
                             f"{selector[0]}/{selector[1]}")
        if not row.get("package_identities") or not isinstance(row.get("dependency_edges"), list):
            raise ValueError(f"extra root closure is incomplete: {selector[0]}/{selector[1]}")
        appended.append(row)
        existing_keys.add(key)

    expanded = dict(base)
    expanded["root_closures"] = existing_rows + appended
    evidence = {
        "schema": 1,
        "architecture": arch,
        "signed_source_snapshots": inventory["source_snapshots"],
        "base_root_count": len(existing_rows),
        "extra_root_count": len(appended),
        "selected_root_count": len(existing_rows) + len(appended),
        "extra_roots": [
            {"source": row["root"]["source"], "name": row["root"]["name"],
             "version": row["root"]["version"], "architecture": row["root"]["architecture"],
             "deb_sha256": row["root"]["sha256"],
             "closure_package_count": len(row["package_identities"]),
             "conversion_keys": sorted(item["conversion_key"] for item in row["package_identities"])}
            for row in appended
        ],
    }
    return expanded, evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--roots", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    expanded, evidence = extend(json.loads(args.base.read_text()),
        json.loads(args.inventory.read_text()), json.loads(args.roots.read_text()))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(expanded, indent=2, sort_keys=True) + "\n")
    args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: evidence[key] for key in
                      ("base_root_count", "extra_root_count", "selected_root_count")}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
