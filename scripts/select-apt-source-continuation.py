#!/usr/bin/env python3
"""Annotate a verified ARM64 inventory and select bounded scheduler jobs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def read(path: Path) -> dict:
    return json.loads(path.read_text())


def annotate(inventory_path: Path, checkpoint_path: Path, output_path: Path) -> dict:
    inventory, checkpoint = read(inventory_path), read(checkpoint_path)
    if inventory.get("arch") != "aarch64" or checkpoint.get("arch") != "aarch64":
        raise ValueError("continuation inputs must both target aarch64")
    retained = {(r["source"], r["name"], r["version"], r["architecture"], r["deb_sha256"])
                for r in checkpoint.get("packages", {}).values()}
    prior = set()
    for closure in inventory.get("root_closures", []):
        for row in closure.get("package_identities", []):
            identity = (row["source"], row["name"], row["version"], row["architecture"], row["sha256"])
            if identity in retained:
                prior.add(row["conversion_key"])
    inventory["verified_prior_conversion_keys"] = sorted(prior)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n")
    return {"fresh_signed_indexes_reused_once": len(inventory.get("verified_sources", [])),
            "verified_prior_conversion_keys": len(prior),
            "checkpoint_records_reattested": len(checkpoint.get("packages", {})),
            "source_snapshots": inventory.get("source_snapshots", {})}


def select(schedule_path: Path, checkpoint_path: Path, inventory_path: Path,
           selected_path: Path, limit: int = 3, max_bytes: int = 67108864) -> dict:
    schedule, checkpoint, inventory = read(schedule_path), read(checkpoint_path), read(inventory_path)
    if schedule.get("arch") != "aarch64" or checkpoint.get("arch") != "aarch64":
        raise ValueError("scheduler inputs must target aarch64")
    jobs = schedule.get("jobs", [])
    if len(jobs) < limit:
        raise ValueError(f"expected {limit} bounded jobs, found {len(jobs)}")
    chosen = jobs[:limit]
    for job in chosen:
        if not isinstance(job.get("id"), str) or not job["id"].startswith("job-"):
            raise ValueError("scheduler returned malformed job identity")
        if int(job.get("deb_download_bytes", -1)) > max_bytes:
            raise ValueError(f"{job['id']} exceeds the {max_bytes}-byte payload cap")
    canonical = json.dumps(schedule, sort_keys=True, separators=(",", ":")).encode()
    checkpoint["plan_sha256"] = hashlib.sha256(canonical).hexdigest()
    checkpoint_path.write_text(json.dumps(checkpoint, indent=2, sort_keys=True) + "\n")
    selected_path.parent.mkdir(parents=True, exist_ok=True)
    selected_path.write_text("".join(job["id"] + "\n" for job in chosen))
    return {"selected_jobs": chosen, "schedule_sha256": hashlib.sha256(schedule_path.read_bytes()).hexdigest(),
            "verified_checkpoint_records": len(checkpoint.get("packages", {})),
            "new_inventory": schedule.get("totals", {}),
            "verified_prior_conversion_keys": len(inventory.get("verified_prior_conversion_keys", []))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("annotate")
    p.add_argument("inventory", type=Path); p.add_argument("checkpoint", type=Path); p.add_argument("output", type=Path)
    p = sub.add_parser("select")
    p.add_argument("schedule", type=Path); p.add_argument("checkpoint", type=Path)
    p.add_argument("inventory", type=Path); p.add_argument("selected_jobs", type=Path)
    p.add_argument("--limit", type=int, default=3); p.add_argument("--max-bytes", type=int, default=67108864)
    args = parser.parse_args()
    try:
        result = annotate(args.inventory, args.checkpoint, args.output) if args.command == "annotate" else \
                 select(args.schedule, args.checkpoint, args.inventory, args.selected_jobs, args.limit, args.max_bytes)
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
