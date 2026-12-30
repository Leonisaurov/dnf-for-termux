#!/usr/bin/env python3
"""Plan deterministic batches from all pinned signed APT indexes without DEB downloads."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.machinery
import json
from pathlib import Path
import sys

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


def conversion_identity(source: str, package: dict, converter_hash: str) -> dict:
    record = {**identity(source, package), "deb_size": int(package["Size"]),
              "converter_sha256": converter_hash}
    record["conversion_key"] = PIPELINE.canonical_hash(record)
    return record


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

    def resolve(seed_source: str, seed: dict) -> tuple[list[tuple[str, dict]], list[tuple[str, str]]]:
        selected: dict[tuple[str, str, str], tuple[str, dict]] = {}
        edges: set[tuple[str, str]] = set()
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
                    edges.add((PIPELINE.package_key(source_id, package),
                               PIPELINE.package_key(resolved["_source_id"], resolved)))
                    pending.append((resolved["_source_id"], resolved))
        return list(selected.values()), sorted(edges)

    return resolve


def dependency_first_stages(closure: list[tuple[str, dict]], edges: list[tuple[str, str]],
                            max_packages: int, max_deb_bytes: int,
                            max_single_package_bytes: int | None = None,
                            key_function=None, initially_satisfied: set[str] | None = None,
                            pack_components: bool = True) -> list[dict]:
    """Collapse dependency cycles, then pack SCCs dependency-first under hard caps."""
    max_single_package_bytes = max_single_package_bytes or max_deb_bytes
    key_function = key_function or PIPELINE.package_key
    initially_satisfied = initially_satisfied or set()
    by_key = {key_function(source, package): (source, package) for source, package in closure}
    sys.setrecursionlimit(max(sys.getrecursionlimit(), len(by_key) * 2 + 100))
    graph = {key: [] for key in by_key}
    for parent, dependency in edges:
        if parent in graph and dependency in graph:
            graph[parent].append(dependency)
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indexes: dict[str, int] = {}
    low: dict[str, int] = {}
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indexes[node] = low[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for child in sorted(graph[node]):
            if child not in indexes:
                visit(child)
                low[node] = min(low[node], low[child])
            elif child in on_stack:
                low[node] = min(low[node], indexes[child])
        if low[node] == indexes[node]:
            component = []
            while True:
                child = stack.pop()
                on_stack.remove(child)
                component.append(child)
                if child == node:
                    break
            components.append(sorted(component))

    for node in sorted(graph):
        if node not in indexes:
            visit(node)
    owner = {node: idx for idx, component in enumerate(components) for node in component}
    deps = {idx: set() for idx in range(len(components))}
    for parent, dependency in edges:
        if parent in owner and dependency in owner and owner[parent] != owner[dependency]:
            deps[owner[parent]].add(owner[dependency])
    ordered: list[int] = []
    done: set[int] = set()

    def order(component: int) -> None:
        if component in done:
            return
        done.add(component)
        for dependency in sorted(deps[component], key=lambda item: components[item]):
            order(dependency)
        ordered.append(component)

    for component in sorted(range(len(components)), key=lambda item: components[item]):
        order(component)
    stages: list[dict] = []
    current: list[str] = []
    current_bytes = 0
    for component in ordered:
        keys = [key for key in components[component] if key not in initially_satisfied]
        if not keys:
            continue
        size = sum(int(by_key[key][1]["Size"]) for key in keys)
        if len(keys) > max_packages:
            raise CANARY.CanaryError(f"cycle-over-package-cap: {len(keys)} packages")
        if size > max_deb_bytes:
            if len(keys) == 1 and size <= max_single_package_bytes:
                if current:
                    stages.append({"package_keys": current, "deb_download_bytes": current_bytes})
                    current, current_bytes = [], 0
                stages.append({"package_keys": keys, "deb_download_bytes": size,
                               "large_singleton": True})
                continue
            reason = "single-package-over-hard-cap" if len(keys) == 1 else "cycle-over-byte-cap"
            raise CANARY.CanaryError(f"{reason}: {len(keys)} packages/{size} bytes")
        if not pack_components:
            stages.append({"package_keys": keys, "deb_download_bytes": size,
                           "scc_size": len(components[component])})
            continue
        if current and (len(current) + len(keys) > max_packages or current_bytes + size > max_deb_bytes):
            stages.append({"package_keys": current, "deb_download_bytes": current_bytes})
            current, current_bytes = [], 0
        current.extend(keys)
        current_bytes += size
    if current:
        stages.append({"package_keys": current, "deb_download_bytes": current_bytes})
    seen: set[str] = set(initially_satisfied)
    for stage in stages:
        reachable: set[str] = set()
        todo = list(stage["package_keys"])
        while todo:
            node = todo.pop()
            for child in graph[node]:
                if child not in reachable:
                    reachable.add(child)
                    todo.append(child)
        stage["prerequisite_keys"] = sorted(reachable & seen)
        seen.update(stage["package_keys"])
    return stages


def plan_inventory(config_path: Path, arch: str, max_packages: int = 16,
                   max_deb_bytes: int = 1048576, checkpoint_path: Path | None = None,
                   cache_root: Path | None = None,
                   max_single_package_bytes: int = 8388608,
                   max_job_deb_bytes: int = 67108864,
                   source_snapshot_dir: Path | None = None) -> dict:
    if max_packages < 1 or max_deb_bytes < 1 or max_single_package_bytes < max_deb_bytes:
        raise ValueError("caps must be positive and singleton cap must be >= normal batch cap")
    if max_job_deb_bytes < max_single_package_bytes:
        raise ValueError("job payload cap must be >= singleton cap")
    config = json.loads(config_path.read_text())
    sources = config["sources"]
    indexes, verified, snapshots, pipeline_snapshots = {}, {}, {}, {}
    for source_id in sorted(sources):
        if source_snapshot_dir is None:
            packages, proof = CANARY.source_packages(
                source_id, sources[source_id], arch, config_path.parent
            )
        else:
            packages, proof = CANARY.source_packages(
                source_id, sources[source_id], arch, config_path.parent,
                snapshot_dir=source_snapshot_dir
            )
        indexes[source_id], verified[source_id] = packages, proof
        snapshot_identity = {
            "source": source_id, "arch": arch,
            "distribution": sources[source_id]["distribution"],
            "component": sources[source_id]["component"],
            "key_fingerprint": proof["key_fingerprint"],
            "inrelease_sha256": proof["inrelease_sha256"],
            "index_sha256": proof["index_sha256"],
        }
        pipeline_snapshots[source_id] = {
            "distribution": sources[source_id]["distribution"],
            "component": sources[source_id]["component"],
            "abi": sources[source_id]["abi"],
            "priority": sources[source_id]["priority"],
            "architectures": sources[source_id]["architectures"],
            "key_fingerprint": proof["key_fingerprint"],
            "inrelease_sha256": proof["inrelease_sha256"],
            "index_sha256": proof["index_sha256"],
            "snapshot_id": PIPELINE.canonical_hash(snapshot_identity),
        }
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
        "bootstrap_target_policy": PIPELINE.sha256(PIPELINE.APT.BOOTSTRAP_TARGET_POLICY),
        "bootstrap_directory_roster": PIPELINE.sha256(
            PIPELINE.APT.bootstrap_owned_directories_path(arch)
        ),
        "coinstall_directory_policy": PIPELINE.APT.coinstall_directory_policy_identity(arch),
        "target_arch": arch,
    }
    prior = json.loads(checkpoint_path.read_text()) if checkpoint_path and checkpoint_path.is_file() else {}
    previous_rows = prior.get("packages", {})
    source_records: dict[str, dict] = {}
    eligible: list[dict] = []
    blocked: list[dict] = []
    already: list[dict] = []
    stale: list[dict] = []
    deferred: list[dict] = []
    batches: list[dict] = []
    split_closures: list[dict] = []
    root_closures: list[dict] = []
    converter_hash = PIPELINE.canonical_hash(converter)
    current_by_key = {PIPELINE.package_key(source_id, package): package
                      for source_id, records in indexes.items() for package in records}
    verified_prior_conversion_keys = set()
    verified_prior_package_keys = set()
    for prior_key, row in previous_rows.items():
        source_id = row.get("source")
        package = current_by_key.get(prior_key)
        if not source_id or source_id not in snapshots or not package:
            continue
        cached = (cache_root / source_id / row.get("rpm_filename", "")) if cache_root else None
        if (row.get("deb_sha256") == package.get("SHA256")
                and row.get("converter_sha256") == converter
                and cached and cached.is_file() and not cached.is_symlink()
                and PIPELINE.sha256(cached) == row.get("rpm_sha256_unsigned")):
            verified_prior_conversion_keys.add(
                conversion_identity(source_id, package, converter_hash)["conversion_key"])
            verified_prior_package_keys.add(prior_key)

    for source_id in sorted(indexes):
        records = indexes[source_id]
        count = {"indexed": len(records), "latest_names": 0, "eligible": 0,
                 "already_identical": 0, "blocked": 0, "deferred": 0,
                 "pending": 0, "split_pending": 0}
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
            same_input = bool(prev and prev.get("deb_sha256") == record["SHA256"])
            same_converter = bool(
                prev and prior.get("converter_sha256") == converter
            )
            valid_cache = bool(cached and cached.is_file() and not cached.is_symlink()
                               and PIPELINE.sha256(cached) == prev.get("rpm_sha256_unsigned"))
            try:
                closure, edges = resolve_indexed(source_id, record)
                CANARY.validate_selection_consistency(closure, sources)
                closure_bytes = sum(int(package["Size"]) for _, package in closure)
                stages = dependency_first_stages(closure, edges, max_packages, max_deb_bytes,
                                                 max_single_package_bytes,
                                                 initially_satisfied=verified_prior_package_keys)
            except CANARY.CanaryError as error:
                message = str(error)
                reason = message.split(":", 1)[0] if ":" in message else "unsplittable-cycle"
                if reason == "single-package-over-hard-cap":
                    oversized = [conversion_identity(sid, package, converter_hash)
                                 for sid, package in closure
                                 if int(package["Size"]) > max_single_package_bytes
                                 and PIPELINE.package_key(sid, package) not in verified_prior_package_keys]
                    deferred.append({**item, "reason": "hard-package-size-cap",
                                     "detail": message, "hard_cap_packages": oversized})
                    count["deferred"] += 1
                    continue
                if reason.startswith("cycle-over-"):
                    blocked.append({**item, "reason": reason, "detail": message})
                    count["blocked"] += 1
                    continue
                if "ambiguous" in message or "conflict" in message:
                    reason = "source-or-provider-collision"
                elif "ABI" in message or "source policy" in message:
                    reason = "abi-or-source-policy"
                else:
                    reason = "missing-or-versioned-provider"
                blocked.append({**item, "reason": reason, "detail": message})
                count["blocked"] += 1
                continue
            closure_identities = {
                PIPELINE.package_key(sid, package): conversion_identity(sid, package, converter_hash)
                for sid, package in closure
            }
            root_closures.append({
                "root": closure_identities[PIPELINE.package_key(source_id, record)],
                "package_identities": sorted(closure_identities.values(), key=lambda row: row["conversion_key"]),
                "dependency_edges": sorted([
                    {"parent": closure_identities[parent]["conversion_key"],
                     "dependency": closure_identities[dependency]["conversion_key"]}
                    for parent, dependency in edges
                ], key=lambda edge: (edge["parent"], edge["dependency"])),
                "status": "verified-prior" if (prev and prev.get("deb_sha256") == record["SHA256"]
                        and same_input and same_converter and valid_cache) else "pending",
            })
            if (same_input and same_converter and valid_cache):
                already.append(item)
                count["already_identical"] += 1
                continue
            eligible.append(item)
            count["eligible"] += 1
            count["pending"] += 1
            batch_digest = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:12]
            closure_key_map = {PIPELINE.package_key(sid, package): (sid, package)
                               for sid, package in closure}
            if len(closure) <= max_packages and closure_bytes <= max_deb_bytes:
                batches.append({"id": f"{source_id}-{record['Package']}-{batch_digest}",
                                "closure_id": batch_digest,
                                "seed": {"source": source_id, "name": record["Package"],
                                         "version": record["Version"],
                                         "architecture": record["Architecture"]},
                                "packages": [{"source": source_id, "name": record["Package"]}],
                                "closure_count": len(closure), "deb_download_bytes": closure_bytes})
                continue
            for stage_index, stage in enumerate(stages, 1):
                stage_packages = [closure_key_map[key] for key in stage["package_keys"]]
                prereqs = [identity(*closure_key_map[key]) for key in stage["prerequisite_keys"]]
                stage_id = f"{source_id}-{record['Package']}-{batch_digest}-stage-{stage_index:03d}"
                batches.append({"id": stage_id, "closure_id": batch_digest,
                                "seed": {"source": source_id, "name": record["Package"],
                                         "version": record["Version"],
                                         "architecture": record["Architecture"]},
                                "packages": [{"source": sid, "name": pkg["Package"]}
                                             for sid, pkg in stage_packages],
                                "prerequisites": prereqs,
                                "closure_count": len(stage_packages),
                                "deb_download_bytes": stage["deb_download_bytes"],
                                "large_singleton": bool(stage.get("large_singleton", False))})
            split_closures.append({**item, "seed": {"source": source_id,
                                   "name": record["Package"], "version": record["Version"],
                                   "architecture": record["Architecture"]},
                                   "stage_count": len(stages),
                                   "closure_count": len(closure),
                                   "stage_ids": [entry["id"] for entry in batches[-len(stages):]]})
            count["split_pending"] += 1

    current_records = {PIPELINE.package_key(source, record): record["SHA256"]
                       for source, packages in indexes.items() for record in packages}
    for key, row in previous_rows.items():
        if key not in current_records or current_records[key] != row.get("deb_sha256"):
            stale.append({"identity": key, "reason": "removed-or-changed-from-signed-index"})

    jobs: list[dict] = []
    job_id = 0
    job_bytes = 0
    cursor = 0
    while cursor < len(batches):
        end = cursor + 1
        while end < len(batches) and batches[end]["closure_id"] == batches[cursor]["closure_id"]:
            end += 1
        group = batches[cursor:end]
        payload = sum(int(batch["deb_download_bytes"]) for batch in group)
        if payload > max_job_deb_bytes:
            seed = group[0]["seed"]
            deferred.append({**seed, "reason": "closure-over-job-storage-cap",
                             "detail": f"dependency stages require {payload} bytes; job cap is {max_job_deb_bytes}"})
            eligible[:] = [row for row in eligible if not all(row.get(k) == seed.get(k)
                                                              for k in ("source", "name", "version", "architecture"))]
            source_records[seed["source"]]["eligible"] -= 1
            source_records[seed["source"]]["pending"] -= 1
            source_records[seed["source"]]["deferred"] += 1
            source_records[seed["source"]]["split_pending"] -= int(len(group) > 1)
            for batch in group:
                batch["deferred"] = True
            for closure in split_closures:
                if all(closure.get(k) == seed.get(k) for k in ("source", "name", "version", "architecture")):
                    closure["deferred"] = True
            cursor = end
            continue
        if not jobs or job_bytes + payload > max_job_deb_bytes:
            job_id += 1
            jobs.append({"id": f"job-{job_id:04d}", "batch_ids": [], "deb_download_bytes": 0})
            job_bytes = 0
        for batch in group:
            batch["job_id"] = jobs[-1]["id"]
            jobs[-1]["batch_ids"].append(batch["id"])
        jobs[-1]["deb_download_bytes"] += payload
        job_bytes += payload
        cursor = end

    conflicts = CANARY.source_conflicts(indexes, sources)
    reason_counts = dict(sorted(Counter(row["reason"] for row in blocked).items()))
    deferred_reason_counts = dict(sorted(Counter(row["reason"] for row in deferred).items()))
    return {
        "schema": 1, "arch": arch, "source_registry": config["source_registry"],
        "source_ids": sorted(sources),
        "source_abis": {source_id: sources[source_id]["abi"] for source_id in sorted(sources)},
        "verified_sources": verified, "source_snapshots": snapshots,
        "pipeline_source_snapshots": pipeline_snapshots,
        "converter_identity": converter, "source_counts": source_records,
        "verified_prior_conversion_keys": sorted(verified_prior_conversion_keys),
        "eligible_pending": eligible, "already_identical": already,
        "blocked": blocked, "deferred": deferred, "stale_checkpoint_rows": stale,
        "source_name_collisions": conflicts, "batches": batches, "jobs": jobs,
        "split_closures": split_closures,
        "root_closures": root_closures,
        "limits": {"packages": max_packages, "deb_bytes": max_deb_bytes,
                   "single_package_bytes": max_single_package_bytes,
                   "job_deb_bytes": max_job_deb_bytes},
        "blocked_reason_counts": reason_counts,
        "deferred_reason_counts": deferred_reason_counts,
        "totals": {"indexed_records": sum(v["indexed"] for v in source_records.values()),
                   "eligible_pending": len(eligible), "already_identical": len(already),
                   "blocked": len(blocked), "deferred": len(deferred),
                   "planned_jobs": len(jobs), "stale_checkpoint_rows": len(stale),
                   "planned_batches": sum(not batch.get("deferred", False) for batch in batches),
                   "deferred_batches": sum(bool(batch.get("deferred", False)) for batch in batches),
                   "split_closures": len([row for row in split_closures if not row.get("deferred")]),
                   "split_pending": len([row for row in split_closures if not row.get("deferred")]),
                   "blocked_reason_counts": reason_counts,
                   "deferred_reason_counts": deferred_reason_counts},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    parser.add_argument("--max-packages", type=int, default=16)
    parser.add_argument("--max-deb-bytes", type=int, default=1048576)
    parser.add_argument("--max-single-package-bytes", type=int, default=8388608,
                        help="larger signed DEBs get their own singleton stage")
    parser.add_argument("--max-job-deb-bytes", type=int, default=67108864,
                        help="maximum cumulative planned DEB payload for one job")
    parser.add_argument("--source-snapshot-dir", type=Path,
                        help="persist the exact signed InRelease/Packages pair used for planning")
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--cache-root", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = plan_inventory(args.config.resolve(), args.arch, args.max_packages,
                            args.max_deb_bytes,
                            args.checkpoint.resolve() if args.checkpoint else None,
                            args.cache_root.resolve() if args.cache_root else None,
                            args.max_single_package_bytes, args.max_job_deb_bytes,
                            args.source_snapshot_dir.resolve() if args.source_snapshot_dir else None)
    PIPELINE.atomic_json(args.out.resolve(), result)
    print(json.dumps(result["totals"], sort_keys=True))
    for source_id, counts in sorted(result["source_counts"].items()):
        print(json.dumps({"source": source_id, **counts}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
