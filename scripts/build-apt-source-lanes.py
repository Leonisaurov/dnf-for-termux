#!/usr/bin/env python3
"""Build opt-in, isolated install-identity lanes from a verified APT inventory."""
from __future__ import annotations

import argparse
import importlib.machinery
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GLOBAL = importlib.machinery.SourceFileLoader(
    "apt_global_schedule", str(ROOT / "scripts/build-apt-source-global-schedule.py")
).load_module()
PIPELINE = GLOBAL.PIPELINE
CANARY = GLOBAL.CANARY


def _identity(item: dict, inventory: dict, converter_hash: str) -> tuple:
    required = ("source", "name", "version", "architecture", "sha256", "deb_size",
                "converter_sha256", "conversion_key")
    if any(key not in item for key in required):
        raise ValueError("package identity is incomplete")
    source = item["source"]
    if source not in inventory["source_abis"]:
        raise ValueError(f"package references unknown source ABI: {source}")
    if item["converter_sha256"] != converter_hash:
        raise ValueError("package converter identity differs from inventory")
    expected = {key: item[key] for key in
                ("source", "name", "version", "architecture", "sha256", "converter_sha256")}
    expected["deb_size"] = int(item["deb_size"])
    if PIPELINE.canonical_hash(expected) != item["conversion_key"]:
        raise ValueError(f"invalid conversion key: {source}/{item['name']}")
    return (CANARY.APT.rpm_version(item["version"]), item["architecture"],
            inventory["source_abis"][source], source, item["sha256"], converter_hash)


def validate_root(root_row: dict, inventory: dict, converter_hash: str) -> tuple[str, dict[str, tuple]]:
    root = root_row.get("root")
    identities = root_row.get("package_identities")
    edges = root_row.get("dependency_edges")
    if not isinstance(root, dict) or not isinstance(identities, list) or not identities:
        raise ValueError("root closure is missing its root or package identities")
    if not isinstance(edges, list):
        raise ValueError("root closure is missing dependency edges")
    keys: dict[str, dict] = {}
    names: dict[str, tuple] = {}
    for item in identities:
        identity = _identity(item, inventory, converter_hash)
        key = item["conversion_key"]
        if key in keys and keys[key] != item:
            raise ValueError("duplicate conversion key has different package data")
        keys[key] = item
        name = item["name"]
        if name in names and names[name] != identity:
            raise ValueError(f"root closure has conflicting install identities for {name}")
        names[name] = identity
    root_key = root.get("conversion_key")
    if root_key not in keys:
        raise ValueError("root identity is absent from its complete closure")
    for edge in edges:
        if (not isinstance(edge, dict) or edge.get("parent") not in keys
                or edge.get("dependency") not in keys):
            raise ValueError("dependency edge escapes or is missing from the closure")
    return root_key, names


def build_lanes(inventory: dict) -> dict:
    if inventory.get("arch") not in ("aarch64", "x86_64"):
        raise ValueError("inventory architecture is invalid")
    converter_hash = PIPELINE.canonical_hash(inventory["converter_identity"])
    if not inventory.get("source_abis") or not inventory.get("source_snapshots"):
        raise ValueError("inventory must retain source ABI and signed snapshot identities")
    rejected = []
    valid = []
    seen_roots = set()
    for row in inventory.get("root_closures", []):
        try:
            root_key, names = validate_root(row, inventory, converter_hash)
            if root_key in seen_roots:
                raise ValueError("duplicate root closure identity")
            seen_roots.add(root_key)
            valid.append((root_key, names, row))
        except (KeyError, TypeError, ValueError) as error:
            raw_root = row.get("root", {}) if isinstance(row, dict) else {}
            rejected.append({"root": raw_root.get("conversion_key") if isinstance(raw_root, dict) else None,
                             "reason": str(error)})

    baseline_inventory = dict(inventory)
    baseline_inventory["root_closures"] = [row for _, _, row in valid]
    baseline = GLOBAL.build_global_schedule(baseline_inventory)
    baseline_deferred_roots = {row["root"] for row in baseline["root_closures"]
                               if row.get("deferred")}

    # Stable first-fit packing: root order and lane tie-breaking both use exact
    # conversion keys. A root is never split and no source preference is applied.
    lanes: list[dict] = []
    for root_key, names, row in sorted(valid, key=lambda value: value[0]):
        compatible = [lane for lane in lanes if all(
            name not in lane["install_identities"] or lane["install_identities"][name] == identity
            for name, identity in names.items()
        )]
        lane = compatible[0] if compatible else {"install_identities": {}, "roots": []}
        if lane not in lanes:
            lanes.append(lane)
        lane["install_identities"].update(names)
        lane["roots"].append((root_key, row))

    result_lanes = []
    for lane in lanes:
        root_rows = [row for _, row in lane["roots"]]
        roots = sorted(key for key, _ in lane["roots"])
        lane_key = PIPELINE.canonical_hash({
            "arch": inventory["arch"], "roots": roots,
            "source_snapshots": inventory["source_snapshots"],
            "converter": converter_hash,
        })[:16]
        lane_id = f"lane-{inventory['arch']}-{lane_key}"
        lane_inventory = dict(inventory)
        lane_inventory["root_closures"] = root_rows
        lane_inventory["verified_prior_conversion_keys"] = [
            key for key in inventory.get("verified_prior_conversion_keys", [])
            if any(key == item["conversion_key"] for row in root_rows
                   for item in row["package_identities"])
        ]
        # Hard-cap roots remain in the top-level report and do not get repeated
        # in every per-lane schedule.
        lane_inventory["deferred"] = []
        schedule = GLOBAL.build_global_schedule(lane_inventory)
        if schedule["totals"]["global_conflict_names"]:
            raise ValueError(f"lane construction emitted conflicting identities: {lane_id}")
        result_lanes.append({
            "id": lane_id, "root_keys": roots, "schedule": schedule,
            "schedule_sha256": PIPELINE.canonical_hash(schedule),
            "schedule_file": f"{lane_id}.json",
            "install_identity_count": len(lane["install_identities"]),
            "conversion_keys": sorted({key for row in root_rows
                                        for key in (item["conversion_key"]
                                                    for item in row["package_identities"])}),
        })

    all_keys = {key for lane in result_lanes for key in lane["conversion_keys"]}
    lane_instances = sum(len(lane["conversion_keys"]) for lane in result_lanes)
    # A conversion key can be referenced by many roots. Count it once globally.
    identities_by_key = {}
    for row in inventory.get("root_closures", []):
        for item in row.get("package_identities", []):
            identities_by_key[item["conversion_key"]] = item
    globally_unique_bytes = sum(int(identities_by_key[key]["deb_size"]) for key in all_keys)
    lane_bytes = sum(sum(int(identities_by_key[key]["deb_size"]) for key in lane["conversion_keys"])
                     for lane in result_lanes)
    prior_keys = set(inventory.get("verified_prior_conversion_keys", []))
    pending_keys = all_keys - prior_keys
    pending_lane_instances = sum(
        len(set(lane["conversion_keys"]) - prior_keys) for lane in result_lanes
    )
    scheduled_root_keys = {
        root["root"]
        for lane in result_lanes
        for root in lane["schedule"]["root_closures"]
        if not root.get("deferred")
    }
    hard_cap_items = {
        item["conversion_key"]: item
        for row in inventory.get("deferred", [])
        for item in row.get("hard_cap_packages", [])
    }
    hard_cap_keys = set(hard_cap_items)
    size_buckets = (("<8MiB", 0, 8), ("8-16MiB", 8, 16), ("16-32MiB", 16, 32),
                    ("32-64MiB", 32, 64), ("64-128MiB", 64, 128),
                    (">=128MiB", 128, None))
    hard_cap_histogram = {}
    for label, lower_mib, upper_mib in size_buckets:
        lower = lower_mib * 1024 * 1024
        upper = upper_mib * 1024 * 1024 if upper_mib is not None else None
        sizes = [int(item["deb_size"]) for item in hard_cap_items.values()
                 if int(item["deb_size"]) >= lower
                 and (upper is None or int(item["deb_size"]) < upper)]
        hard_cap_histogram[label] = {"packages": len(sizes), "deb_bytes": sum(sizes)}
    inventory_blocked = inventory.get("blocked", [])
    inventory_deferred = inventory.get("deferred", [])

    def reason_counts(rows: list[dict]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows:
            reason = str(row.get("reason", "unspecified"))
            counts[reason] = counts.get(reason, 0) + 1
        return dict(sorted(counts.items()))

    lane_deferred_keys = {
        key for lane in result_lanes for deferred in lane["schedule"].get("deferred", [])
        for key in deferred.get("conversion_keys", [])
    }
    return {
        "schema": 1, "plan_type": "isolated-install-identity-lanes",
        "arch": inventory["arch"], "source_registry": inventory["source_registry"],
        "source_snapshots": inventory["source_snapshots"],
        "converter_identity_sha256": converter_hash,
        "root_assignments": {root: lane["id"] for lane in result_lanes for root in lane["root_keys"]},
        "lanes": result_lanes, "rejected_roots": rejected,
        "inventory_blocked_by_reason": reason_counts(inventory_blocked),
        "inventory_deferred_by_reason": reason_counts(inventory_deferred),
        "inventory_deferred": inventory_deferred,
        "totals": {
            "input_roots": len(inventory.get("root_closures", [])),
            "validated_roots": len(valid), "rejected_roots": len(rejected),
            "lane_count": len(result_lanes),
            "scheduled_roots": sum(len(lane["root_keys"]) for lane in result_lanes),
            "baseline_single_lane_deferred_roots": len(baseline_deferred_roots),
            "recovered_single_lane_deferred_roots": len(baseline_deferred_roots & scheduled_root_keys),
            "residual_lane_deferred_roots": sum(
                sum(bool(root.get("deferred")) for root in lane["schedule"]["root_closures"])
                for lane in result_lanes
            ),
            "baseline_single_lane_conflict_names": baseline["totals"]["global_conflict_names"],
            "lane_conversion_instances": lane_instances,
            "globally_unique_conversion_keys": len(all_keys),
            "cross_lane_duplicate_keys": lane_instances - len(all_keys),
            "lane_conversion_deb_bytes": lane_bytes,
            "globally_unique_conversion_deb_bytes": globally_unique_bytes,
            "duplicate_cross_lane_deb_bytes": lane_bytes - globally_unique_bytes,
            "lane_new_conversion_instances": pending_lane_instances,
            "lane_new_conversion_deb_bytes": sum(
                lane["schedule"]["totals"]["new_unique_deb_bytes"] for lane in result_lanes
            ),
            "globally_unique_new_conversion_keys": len(pending_keys),
            "globally_unique_new_conversion_deb_bytes": sum(
                int(identities_by_key[key]["deb_size"]) for key in pending_keys
            ),
            "duplicate_cross_lane_new_deb_bytes": sum(
                lane["schedule"]["totals"]["new_unique_deb_bytes"] for lane in result_lanes
            ) - sum(int(identities_by_key[key]["deb_size"]) for key in pending_keys),
            "scheduled_batches": sum(lane["schedule"]["totals"]["scheduled_batches"]
                                     for lane in result_lanes),
            "scheduled_jobs": sum(lane["schedule"]["totals"]["scheduled_jobs"]
                                  for lane in result_lanes),
            "hard_cap_deferred_unique_packages": len(hard_cap_keys),
            "hard_cap_deferred_total_deb_bytes": sum(
                int(item["deb_size"]) for item in hard_cap_items.values()
            ),
            "hard_cap_deferred_max_deb_bytes": max(
                (int(item["deb_size"]) for item in hard_cap_items.values()), default=0
            ),
            "hard_cap_deferred_size_histogram": hard_cap_histogram,
            "inventory_blocked_roots": len(inventory_blocked),
            "inventory_deferred_roots": len(inventory_deferred),
            "lane_deferred_unique_conversions": sum(
                lane["schedule"]["totals"]["deferred_unique_conversions"]
                for lane in result_lanes
            ),
            "residual_unique_deferred_conversion_keys": len(lane_deferred_keys | hard_cap_keys),
        },
    }


def write_lane_plan(inventory_path: Path, out_dir: Path) -> dict:
    inventory = json.loads(inventory_path.read_text())
    plan = build_lanes(inventory)
    out_dir.mkdir(parents=True, exist_ok=True)
    for lane in plan["lanes"]:
        GLOBAL.PIPELINE.atomic_json(out_dir / lane["schedule_file"], lane["schedule"])
        del lane["schedule"]
    GLOBAL.PIPELINE.atomic_json(out_dir / f"lanes-{plan['arch']}.json", plan)
    return plan


def safe_lane_id(value: str) -> str:
    if not re.fullmatch(r"lane-(?:aarch64|x86_64)-[0-9a-f]{16}", value):
        raise ValueError("invalid lane identifier")
    return value


def lane_execution_paths(lane_id: str, work_root: Path, out_root: Path,
                         checkpoint_root: Path) -> tuple[Path, Path, Path]:
    lane_id = safe_lane_id(lane_id)
    return (work_root / lane_id, out_root / lane_id, checkpoint_root / f"{lane_id}.json")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory-plan", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    plan = write_lane_plan(args.inventory_plan, args.out_dir.resolve())
    print(json.dumps(plan["totals"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
