#!/usr/bin/env python3
"""Serialize a deduplicated, source-exact conversion schedule from a signed inventory plan."""
from __future__ import annotations

import argparse
import importlib.machinery
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNER = importlib.machinery.SourceFileLoader(
    "apt_inventory_planner", str(ROOT / "scripts/plan-apt-source-inventory.py")
).load_module()
PIPELINE = PLANNER.PIPELINE
CANARY = PLANNER.CANARY


def build_global_schedule(inventory: dict, quarantine: list[dict] | None = None) -> dict:
    arch = inventory["arch"]
    converter_hash = PIPELINE.canonical_hash(inventory["converter_identity"])
    by_key: dict[str, tuple[str, dict]] = {}
    source_snapshots = inventory.get("source_snapshots", {})
    active_quarantine = {
        (row.get("source"), row.get("name"), row.get("version"),
         row.get("architecture"), row.get("sha256"))
        for row in (quarantine or [])
        if row.get("source_snapshot_id") == source_snapshots.get(row.get("source"))
    }
    stale_quarantine = [row for row in (quarantine or [])
                        if row.get("source_snapshot_id") != source_snapshots.get(row.get("source"))]
    root_rows = []
    quarantined_roots = []
    for row in inventory.get("root_closures", []):
        matches = [item for item in row["package_identities"]
                   if (item["source"], item["name"], item["version"],
                       item["architecture"], item["sha256"]) in active_quarantine]
        if matches:
            quarantined_roots.append({
                "root": row["root"]["conversion_key"],
                "reason": "previous-source-404-same-signed-snapshot",
                "quarantined_identities": [
                    {"source": item["source"], "name": item["name"], "version": item["version"],
                     "architecture": item["architecture"], "sha256": item["sha256"]}
                    for item in matches
                ],
            })
            continue
        root_rows.append(row)
    root_contexts: dict[str, set[str]] = {}
    edges: set[tuple[str, str]] = set()
    roots: list[dict] = []

    for root_row in root_rows:
        root = root_row["root"]
        root_key = root["conversion_key"]
        package_keys = []
        for item in root_row["package_identities"]:
            if item.get("converter_sha256") != converter_hash:
                raise ValueError("root closure converter identity does not match inventory")
            key = item["conversion_key"]
            expected = {k: item[k] for k in ("source", "name", "version", "architecture", "sha256", "converter_sha256")}
            expected["deb_size"] = int(item["deb_size"])
            if PIPELINE.canonical_hash(expected) != key:
                raise ValueError(f"invalid conversion key for {item['source']}/{item['name']}")
            record = {"Package": item["name"], "Version": item["version"],
                      "Architecture": item["architecture"], "SHA256": item["sha256"],
                      "Size": int(item["deb_size"])}
            prior = by_key.get(key)
            if prior and (prior[0] != item["source"] or prior[1] != record):
                raise ValueError(f"conversion-key collision: {key}")
            by_key[key] = (item["source"], record)
            package_keys.append(key)
            root_contexts.setdefault(key, set()).add(root_key)
        if root_key not in package_keys:
            raise ValueError("root closure does not contain its exact root identity")
        root_edges = []
        for edge in root_row["dependency_edges"]:
            parent, dependency = edge["parent"], edge["dependency"]
            if parent not in package_keys or dependency not in package_keys:
                raise ValueError("root dependency edge escapes its signed closure")
            edges.add((parent, dependency))
            root_edges.append({"parent": parent, "dependency": dependency})
        roots.append({"root": root_key, "status": root_row.get("status", "pending"),
                      "package_keys": sorted(set(package_keys)),
                      "dependency_edges": sorted(root_edges, key=lambda x: (x["parent"], x["dependency"]))})

    prior = set(inventory.get("verified_prior_conversion_keys", []))
    if not prior <= set(by_key):
        # A verified checkpoint package may be outside every newly selected closure.
        # It need not appear in this transaction schedule and is not an inventory error.
        prior &= set(by_key)

    hard_cap_packages = {}
    for root_row in inventory.get("deferred", []):
        for item in root_row.get("hard_cap_packages", []):
            if item.get("converter_sha256") != converter_hash:
                raise ValueError("deferred package converter identity does not match inventory")
            expected = {k: item[k] for k in ("source", "name", "version", "architecture", "sha256", "converter_sha256")}
            expected["deb_size"] = int(item["deb_size"])
            key = item["conversion_key"]
            if PIPELINE.canonical_hash(expected) != key:
                raise ValueError(f"invalid deferred conversion key: {item['source']}/{item['name']}")
            hard_cap_packages[key] = item

    closure = [by_key[key] for key in sorted(by_key)]
    key_by_object = {id(package): key for key, (_source, package) in by_key.items()}
    total_unique_bytes = sum(int(package["Size"]) for _, package in closure)
    max_nodes = max(1, len(closure) + 1)
    stages = PLANNER.dependency_first_stages(
        closure, sorted(edges), max_nodes, max(1, total_unique_bytes + 1),
        max(1, total_unique_bytes + 1),
        key_function=lambda _source, package: key_by_object[id(package)],
        initially_satisfied=prior, pack_components=False,
    )

    limits = inventory["limits"]
    max_packages = int(limits["packages"])
    normal_bytes = int(limits["deb_bytes"])
    singleton_bytes = int(limits["single_package_bytes"])
    job_bytes = int(limits["job_deb_bytes"])
    if not (0 < normal_bytes <= singleton_bytes <= job_bytes):
        raise ValueError("inventory size caps are inconsistent")
    deferred_keys: set[str] = set()
    deferred = []
    accepted_stages = []

    # Reject conflicting install identities globally before execution. This is
    # separate from prerequisites: each batch carries only graph-reachable
    # dependencies that were not already satisfied by verified checkpoint rows.
    by_install_name: dict[str, list[str]] = {}
    for key, (_source, package) in by_key.items():
        by_install_name.setdefault(package["Package"], []).append(key)
    for name, keys in sorted(by_install_name.items()):
        install_identities = set()
        for key in keys:
            source, package = by_key[key]
            install_identities.add((
                CANARY.APT.rpm_version(package["Version"]), package["Architecture"],
                inventory["source_abis"][source], source, package["SHA256"],
            ))
        if len(install_identities) > 1:
            ordered = sorted(keys)
            deferred_keys.update(ordered)
            deferred.append({"conversion_keys": ordered,
                             "reason": "global-install-identity-conflict",
                             "package_name": name})

    for stage in stages:
        keys = stage["package_keys"]
        size = sum(int(by_key[key][1]["Size"]) for key in keys)
        conflict_names: dict[tuple[str, str], set[tuple[str, str]]] = {}
        for key in keys:
            source, package = by_key[key]
            conflict_names.setdefault((package["Package"], package["Architecture"]), set()).add(
                (source, package["Version"]))
        conflict = any(len(variants) > 1 for variants in conflict_names.values())
        if conflict:
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "conflicting-context-scc"})
        elif len(keys) > max_packages:
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "cycle-over-package-cap"})
        elif any(int(by_key[key][1]["Size"]) > singleton_bytes for key in keys):
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "hard-package-size-cap"})
        elif size > normal_bytes and len(keys) != 1:
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "cycle-over-normal-byte-cap"})
        elif size > job_bytes:
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "job-storage-cap"})
        else:
            accepted_stages.append(stage)

    # If an exact prerequisite is deferred, defer its dependents too. Never emit
    # a runnable root plan with a missing dependency artifact.
    changed = True
    while changed:
        changed = False
        for parent, dependency in edges:
            if dependency in deferred_keys and parent not in deferred_keys and parent not in prior:
                deferred_keys.add(parent)
                deferred.append({"conversion_keys": [parent], "reason": "deferred-prerequisite"})
                changed = True

    batches = []
    for stage in accepted_stages:
        keys = [key for key in stage["package_keys"] if key not in deferred_keys and key not in prior]
        if not keys:
            continue
        size = sum(int(by_key[key][1]["Size"]) for key in keys)
        prereqs = sorted(set(stage["prerequisite_keys"]) - set(keys))
        if any(key in deferred_keys for key in prereqs):
            deferred_keys.update(keys)
            deferred.append({"conversion_keys": keys, "reason": "deferred-prerequisite"})
            continue
        batch_hash = PIPELINE.canonical_hash({"arch": arch, "keys": keys,
                                               "converter": converter_hash,
                                               "limits": limits})[:16]
        batches.append({
            "id": f"global-{arch}-{batch_hash}", "packages": [
                {"source": by_key[key][0], "name": by_key[key][1]["Package"],
                 "version": by_key[key][1]["Version"],
                 "architecture": by_key[key][1]["Architecture"],
                 "sha256": by_key[key][1]["SHA256"], "conversion_key": key}
                for key in keys
            ],
            "package_keys": keys,
            "prerequisites": [
                {"conversion_key": key, "source": by_key[key][0],
                 "name": by_key[key][1]["Package"], "version": by_key[key][1]["Version"],
                 "architecture": by_key[key][1]["Architecture"], "sha256": by_key[key][1]["SHA256"]}
                for key in prereqs if key in by_key
            ],
            "deb_download_bytes": size,
            "large_singleton": size > normal_bytes,
            "root_contexts": sorted({root for key in keys for root in root_contexts.get(key, set())}),
        })

    jobs = []
    used = 0
    for batch in batches:
        amount = int(batch["deb_download_bytes"])
        if not jobs or used + amount > job_bytes:
            jobs.append({"id": f"job-{len(jobs) + 1:04d}", "batch_ids": [], "deb_download_bytes": 0})
            used = 0
        batch["job_id"] = jobs[-1]["id"]
        jobs[-1]["batch_ids"].append(batch["id"])
        jobs[-1]["deb_download_bytes"] += amount
        used += amount

    total_root_refs = sum(len(root["package_keys"]) for root in roots)
    root_bytes = sum(int(by_key[key][1]["Size"]) for root in roots for key in root["package_keys"])
    unique_pending = [key for key in by_key if key not in prior and key not in deferred_keys]
    unique_bytes = sum(int(by_key[key][1]["Size"]) for key in unique_pending)
    global_conflict_names = sorted({row["package_name"] for row in deferred
                                    if row["reason"] == "global-install-identity-conflict"})
    global_conflict_keys = {key for row in deferred
                            if row["reason"] == "global-install-identity-conflict"
                            for key in row["conversion_keys"]}
    for root in roots:
        root["deferred"] = any(key in deferred_keys for key in root["package_keys"])
        if root["deferred"]:
            root["status"] = "deferred-prerequisite-or-context"

    return {
        "schema": 1, "schedule_type": "global-source-exact-conversion",
        "source_registry": inventory["source_registry"], "source_ids": inventory["source_ids"],
        "arch": arch, "verified_sources": inventory["verified_sources"],
        "source_snapshots": inventory["source_snapshots"],
        "converter_identity": inventory["converter_identity"],
        "converter_identity_sha256": converter_hash,
        "limits": limits, "batches": batches, "jobs": jobs,
        "root_closures": roots, "verified_prior_conversion_keys": sorted(prior),
        "quarantined_roots": quarantined_roots,
        "stale_quarantine_records": stale_quarantine,
        "hard_cap_deferred_packages": [hard_cap_packages[key] for key in sorted(hard_cap_packages)],
        "inventory_deferred_roots": inventory.get("deferred", []),
        "deferred": deferred,
        "totals": {
            "root_batches_before_dedup": inventory.get("totals", {}).get("planned_batches", 0),
            "root_jobs_before_dedup": inventory.get("totals", {}).get("planned_jobs", 0),
            "inventory_deferred_roots": len(inventory.get("deferred", [])),
            "source_404_quarantined_roots": len(quarantined_roots),
            "hard_cap_deferred_unique_packages": len(hard_cap_packages),
            "root_package_references_before_dedup": total_root_refs,
            "root_deb_bytes_before_dedup": root_bytes,
            "unique_conversion_identities": len(by_key),
            "verified_prior_reuse": len(prior - deferred_keys),
            "new_unique_conversions": len(unique_pending),
            "new_unique_deb_bytes": unique_bytes,
            "scheduled_batches": len(batches), "scheduled_jobs": len(jobs),
            "global_conflict_names": len(global_conflict_names),
            "global_conflict_deferred_roots": sum(
                any(key in global_conflict_keys for key in root["package_keys"])
                for root in roots
            ),
            "deferred_unique_conversions": len(deferred_keys | set(hard_cap_packages)),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory-plan", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--quarantine-json", type=Path,
                        help="optional exact-identity 404 ledger scoped to signed source snapshots")
    args = parser.parse_args()
    inventory = json.loads(args.inventory_plan.read_text())
    quarantine = json.loads(args.quarantine_json.read_text()) if args.quarantine_json else []
    result = build_global_schedule(inventory, quarantine)
    PIPELINE.atomic_json(args.out.resolve(), result)
    print(json.dumps(result["totals"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
