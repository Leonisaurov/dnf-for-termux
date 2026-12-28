#!/usr/bin/env python3
"""Plan deterministic batches from all pinned signed APT indexes without DEB downloads."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
PIPELINE = importlib.machinery.SourceFileLoader(
    "resume_apt_source_pipeline", str(ROOT / "scripts/resume-apt-source-pipeline.py")
).load_module()


def identity(source: str, package: dict) -> dict:
    return {"source": source, "name": package["Package"], "version": package["Version"],
            "architecture": package["Architecture"], "sha256": package["SHA256"]}


def indexed_resolver(indexes: dict[str, list[dict]], sources: dict, arch: str):
    """Reuse the canary's exact policy with O(1) name/provider candidate lookup."""
    by_atom: dict[str, list[dict]] = {}
    for source_id, records in indexes.items():
        for record in records:
            record["_source_id"] = source_id
            record["_source_abi"] = sources[source_id]["abi"]
            record["_source_priority"] = sources[source_id]["priority"]
            by_atom.setdefault(record["Package"], []).append(record)
            for provided in CANARY.APT.split_relation(record.get("Provides", ""), ","):
                parsed = CANARY.APT.parse_atom(provided)
                if parsed:
                    by_atom.setdefault(parsed[0], []).append(record)

    def resolve(seed_source: str, seed: dict) -> list[tuple[str, dict]]:
        selected: dict[tuple[str, str, str], tuple[str, dict]] = {}
        pending = [(seed_source, seed)]
        while pending:
            source_id, package = pending.pop(0)
            key = (source_id, package["Package"], package["Version"])
            if key in selected:
                continue
            selected[key] = (source_id, package)
            source = sources[source_id]
            for field in ("Pre-Depends", "Depends"):
                for group in CANARY.APT.split_relation(package.get(field, ""), ","):
                    choices = []
                    errors = []
                    for alternative in CANARY.APT.split_relation(group, "|"):
                        if not CANARY.APT.relation_applies(alternative, arch):
                            continue
                        atom = CANARY.APT.parse_atom(alternative)
                        if atom is None:
                            errors.append(alternative)
                        else:
                            choices.append(atom)
                    if errors:
                        raise CANARY.CanaryError(f"cannot parse {field} of {package['Package']}: "
                                                 + "; ".join(errors))
                    if not choices:
                        continue
                    resolved = None
                    for atom in choices:
                        candidates = by_atom.get(atom[0], [])
                        try:
                            resolved = CANARY._choose_atom(source, atom, candidates, arch)
                            break
                        except CANARY.CanaryError as error:
                            if "no dependency candidate" not in str(error):
                                raise
                    if resolved is None:
                        raise CANARY.CanaryError(f"cannot resolve {field} of {package['Package']}: {group}")
                    pending.append((resolved["_source_id"], resolved))
        return list(selected.values())

    return resolve


def plan_inventory(config_path: Path, arch: str, max_packages: int = 16,
                   max_deb_bytes: int = 1048576, checkpoint_path: Path | None = None,
                   cache_root: Path | None = None) -> dict:
    config = json.loads(config_path.read_text())
    sources = config["sources"]
    indexes, verified, snapshots = {}, {}, {}
    for source_id in sorted(sources):
        packages, proof = CANARY.source_packages(source_id, sources[source_id], arch, config_path.parent)
        indexes[source_id], verified[source_id] = packages, proof
        snapshots[source_id] = PIPELINE.canonical_hash({
            "source": source_id, "arch": arch,
            "distribution": sources[source_id]["distribution"],
            "component": sources[source_id]["component"],
            "key_fingerprint": proof["key_fingerprint"],
            "inrelease_sha256": proof["inrelease_sha256"], "index_sha256": proof["index_sha256"],
        })

    resolve_indexed = indexed_resolver(indexes, sources, arch)

    converter = {
        "apt_converter": PIPELINE.sha256(ROOT / "scripts/termux-apt-to-rpm.py"),
        "source_verifier": PIPELINE.sha256(ROOT / "scripts/termux-apt-source-canary.py"),
        "pipeline": PIPELINE.sha256(ROOT / "scripts/resume-apt-source-pipeline.py"),
    }
    prior = json.loads(checkpoint_path.read_text()) if checkpoint_path and checkpoint_path.is_file() else {}
    previous_rows = prior.get("packages", {})
    source_records: dict[str, dict] = {}
    eligible: list[dict] = []
    blocked: list[dict] = []
    already: list[dict] = []
    stale: list[dict] = []
    batches: list[dict] = []

    for source_id in sorted(indexes):
        records = indexes[source_id]
        count = {"indexed": len(records), "latest_names": 0, "eligible": 0,
                 "already_identical": 0, "blocked": 0, "pending": 0}
        per_name: dict[str, list[dict]] = {}
        for record in records:
            per_name.setdefault(record["Package"], []).append(record)
        latest_records = []
        for name in sorted(per_name):
            try:
                selected = CANARY.latest_package(per_name[name], name, arch)
                latest_records.append(selected)
                for record in per_name[name]:
                    if record is not selected:
                        blocked.append({**identity(source_id, record), "reason": "superseded-version",
                                        "detail": f"newer signed version selected: {selected['Version']}"})
                        count["blocked"] += 1
            except CANARY.CanaryError as error:
                for record in per_name[name]:
                    blocked.append({**identity(source_id, record), "reason": "ambiguous-source-version",
                                    "detail": str(error)})
                    count["blocked"] += 1
        count["latest_names"] = len(latest_records)
        source_records[source_id] = count
        for record in latest_records:
            item = identity(source_id, record)
            key = PIPELINE.package_key(source_id, record)
            prev = previous_rows.get(key)
            cached = cache_root / source_id / (prev.get("rpm_filename", "") if prev else "") if cache_root else None
            same_snapshot = bool(prev and prev.get("snapshot_id") == snapshots[source_id])
            same_converter = bool(prev and prior.get("converter_sha256", {}).get("apt_converter") == converter["apt_converter"]
                                  and prior.get("converter_sha256", {}).get("source_verifier") == converter["source_verifier"]
                                  and prior.get("converter_sha256", {}).get("pipeline") == converter["pipeline"])
            valid_cache = bool(cached and cached.is_file() and not cached.is_symlink()
                               and PIPELINE.sha256(cached) == prev.get("rpm_sha256_unsigned"))
            if (prev and prev.get("deb_sha256") == record["SHA256"] and same_snapshot
                    and same_converter and valid_cache):
                already.append(item)
                count["already_identical"] += 1
                continue
            try:
                closure = resolve_indexed(source_id, record)
                CANARY.validate_selection_consistency(closure, sources)
                closure_bytes = sum(int(package["Size"]) for _, package in closure)
                if len(closure) > max_packages or closure_bytes > max_deb_bytes:
                    raise CANARY.CanaryError(
                        f"closure exceeds batch cap: {len(closure)} packages/{closure_bytes} bytes"
                    )
            except CANARY.CanaryError as error:
                reason = "dependency-abi-or-collision"
                message = str(error)
                if "ambiguous" in message or "conflict" in message:
                    reason = "dependency-provider-collision"
                elif "ABI" in message or "source policy" in message:
                    reason = "dependency-or-abi-policy"
                blocked.append({**item, "reason": reason, "detail": message})
                count["blocked"] += 1
                continue
            eligible.append(item)
            count["eligible"] += 1
            count["pending"] += 1
            batch_digest = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:12]
            batches.append({"id": f"{source_id}-{record['Package']}-{batch_digest}",
                            "packages": [{"source": source_id, "name": record["Package"]}],
                            "closure_count": len(closure), "deb_download_bytes": closure_bytes})

    current_records = {PIPELINE.package_key(source, record): record["SHA256"]
                       for source, packages in indexes.items() for record in packages}
    for key, row in previous_rows.items():
        if key not in current_records or current_records[key] != row.get("deb_sha256"):
            stale.append({"identity": key, "reason": "removed-or-changed-from-signed-index"})

    conflicts = CANARY.source_conflicts(indexes, sources)
    return {
        "schema": 1, "arch": arch, "source_registry": config["source_registry"],
        "verified_sources": verified, "source_snapshots": snapshots,
        "converter_identity": converter, "source_counts": source_records,
        "eligible_pending": eligible, "already_identical": already,
        "blocked": blocked, "stale_checkpoint_rows": stale,
        "source_name_collisions": conflicts, "batches": batches,
        "totals": {"indexed_records": sum(v["indexed"] for v in source_records.values()),
                   "eligible_pending": len(eligible), "already_identical": len(already),
                   "blocked": len(blocked), "stale_checkpoint_rows": len(stale),
                   "planned_batches": len(batches)},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    parser.add_argument("--max-packages", type=int, default=16)
    parser.add_argument("--max-deb-bytes", type=int, default=1048576)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--cache-root", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = plan_inventory(args.config.resolve(), args.arch, args.max_packages,
                            args.max_deb_bytes,
                            args.checkpoint.resolve() if args.checkpoint else None,
                            args.cache_root.resolve() if args.cache_root else None)
    PIPELINE.atomic_json(args.out.resolve(), result)
    print(json.dumps(result["totals"], sort_keys=True))
    for source_id, counts in sorted(result["source_counts"].items()):
        print(json.dumps({"source": source_id, **counts}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
