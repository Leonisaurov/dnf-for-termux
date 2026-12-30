#!/usr/bin/env python3
"""Convert bounded deterministic batches from the pinned ten-source APT registry.

Every configured source index is signature- and digest-verified on each run.
The local checkpoint is tied to the complete signed snapshot set and converter
hashes; completed RPMs are reused only when their identity and bytes match.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
APT = CANARY.APT


class PipelineError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_hash(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def stage_unsigned(source_path: Path, output_path: Path, expected_sha256: str) -> None:
    if source_path.is_symlink() or not source_path.is_file() or sha256(source_path) != expected_sha256:
        raise PipelineError(f"unsigned RPM cache validation failed: {source_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(output_path.name + ".tmp")
    shutil.copyfile(source_path, temporary)
    temporary.replace(output_path)


def package_key(source: str, package: dict) -> str:
    return "/".join((source, package["Package"], package["Version"], package["Architecture"]))


def run_batch(config_path: Path, plan_path: Path, batch_id: str, arch: str,
              work: Path, output: Path, checkpoint_path: Path,
              roll_forward: bool = False,
              source_snapshot_dir: Path | None = None) -> dict:
    config = json.loads(config_path.read_text())
    plan = json.loads(plan_path.read_text())
    sources = config["sources"]
    batches = {batch["id"]: batch for batch in plan["batches"]}
    if len(batches) != len(plan["batches"]):
        raise PipelineError("pipeline plan contains duplicate batch IDs")
    if plan.get("source_registry") != config.get("source_registry"):
        raise PipelineError("pipeline plan source registry does not match source configuration")
    if batch_id not in batches:
        raise PipelineError(f"unknown batch id: {batch_id}")
    if arch != plan.get("arch"):
        raise PipelineError(f"pipeline plan architecture {plan.get('arch')} != requested {arch}")
    # Do this before fetching or trusting any checkpoint/cache for the target.
    APT.bootstrap_owned_directories(arch)
    if set(sources) != set(plan.get("source_ids", [])):
        raise PipelineError("plan source IDs do not exactly match configured source registry")

    converter_hashes = {
        "apt_converter": sha256(ROOT / "scripts/termux-apt-to-rpm.py"),
        "source_verifier": sha256(ROOT / "scripts/termux-apt-source-canary.py"),
        "pipeline": sha256(Path(__file__)),
        "bootstrap_target_policy": sha256(APT.BOOTSTRAP_TARGET_POLICY),
        "bootstrap_directory_roster": sha256(APT.bootstrap_owned_directories_path(arch)),
        "coinstall_directory_policy": APT.coinstall_directory_policy_identity(arch),
        "target_arch": arch,
    }
    plan_hash = canonical_hash(plan)
    indexes, verifications, snapshots = {}, {}, {}
    for source_id in plan["source_ids"]:
        if source_snapshot_dir is None:
            records, verified = CANARY.source_packages(
                source_id, sources[source_id], arch, config_path.parent
            )
        else:
            records, verified = CANARY.source_packages(
                source_id, sources[source_id], arch, config_path.parent,
                snapshot_dir=source_snapshot_dir, require_existing_snapshot=True
            )
        indexes[source_id] = records
        verifications[source_id] = verified
        snapshots[source_id] = {
            "distribution": sources[source_id]["distribution"],
            "component": sources[source_id]["component"],
            "abi": sources[source_id]["abi"],
            "priority": sources[source_id]["priority"],
            "architectures": sources[source_id]["architectures"],
            "key_fingerprint": verified["key_fingerprint"],
            "inrelease_sha256": verified["inrelease_sha256"],
            "index_sha256": verified["index_sha256"],
            "snapshot_id": canonical_hash({
                "source": source_id, "arch": arch,
                "distribution": sources[source_id]["distribution"],
                "component": sources[source_id]["component"],
                "key_fingerprint": verified["key_fingerprint"],
                "inrelease_sha256": verified["inrelease_sha256"],
                "index_sha256": verified["index_sha256"],
            }),
        }

    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text())
        for field, expected in (("schema", 1), ("arch", arch),
                                ("source_registry", config["source_registry"]),
                                ("plan_sha256", plan_hash)):
            if checkpoint.get(field) != expected:
                raise PipelineError(f"checkpoint {field} differs; start a new checkpoint for this snapshot")
        converter_changed = checkpoint.get("converter_sha256") != converter_hashes
        snapshots_changed = checkpoint.get("source_snapshots") != snapshots
        if (converter_changed or snapshots_changed) and not roll_forward:
            reasons = []
            if snapshots_changed:
                reasons.append("signed source snapshots changed")
            if converter_changed:
                reasons.append("converter identity changed")
            raise PipelineError(
                "; ".join(reasons) + "; use --roll-forward to create a new checkpoint generation"
            )
        if converter_changed or snapshots_changed:
            previous_rows = checkpoint.get("packages", {})
            retained = {}
            if not converter_changed:
                for key, row in previous_rows.items():
                    if (row.get("snapshot_id") == snapshots.get(row.get("source"), {}).get("snapshot_id")
                            and row.get("converter_sha256") == converter_hashes):
                        retained[key] = row
            checkpoint = {
                "schema": 1, "arch": arch, "source_registry": config["source_registry"],
                "plan_sha256": plan_hash, "converter_sha256": converter_hashes,
                "source_snapshots": snapshots, "packages": retained,
                "batches": {}, "generation": int(checkpoint.get("generation", 0)) + 1,
            }
    else:
        checkpoint = {
            "schema": 1, "arch": arch, "source_registry": config["source_registry"],
            "plan_sha256": plan_hash, "converter_sha256": converter_hashes,
            "source_snapshots": snapshots, "packages": {}, "batches": {}, "generation": 0,
        }

    batch = batches[batch_id]
    request_keys = [(request.get("source"), request.get("name"), request.get("version"),
                     request.get("architecture"), request.get("sha256"))
                    for request in batch.get("packages", [])]
    if len(set(request_keys)) != len(request_keys):
        raise PipelineError(f"batch {batch_id} contains duplicate package requests")
    selected = []
    dependency_map: dict[str, list[dict]] = {}
    for request in batch["packages"]:
        source_id, name = request["source"], request["name"]
        if source_id not in indexes:
            raise PipelineError(f"batch references unknown source {source_id}")
        if request.get("version") is not None:
            matches = [package for package in indexes[source_id]
                       if package["Package"] == name
                       and package["Version"] == request["version"]
                       and package["Architecture"] == request.get("architecture", arch)
                       and package["SHA256"] == request.get("sha256")]
            if len(matches) != 1:
                raise PipelineError(f"batch exact identity does not match one signed package: {source_id}/{name}")
            seed = matches[0]
            conversion_identity = {
                "source": source_id, "name": seed["Package"], "version": seed["Version"],
                "architecture": seed["Architecture"], "sha256": seed["SHA256"],
                "deb_size": int(seed["Size"]),
                "converter_sha256": canonical_hash(converter_hashes),
            }
            if (request.get("conversion_key")
                    and canonical_hash(conversion_identity) != request["conversion_key"]):
                raise PipelineError(f"batch conversion key differs from current signed input: {source_id}/{name}")
        else:
            seed = CANARY.latest_package(indexes[source_id], name, arch)
        closure = CANARY.resolve_dependency_closure(source_id, seed, indexes, sources, arch)
        selected.extend(closure)
        for package_source, package in closure:
            key = package_key(package_source, package)
            dependency_map[key] = [
                {"source": dep_source, "name": dependency["Package"],
                 "version": dependency["Version"]}
                for dep_source, dependency in closure
                if (dep_source, dependency["Package"], dependency["Version"])
                != (package_source, package["Package"], package["Version"])
            ]
    all_closure = list(selected)
    prerequisite_keys = set()
    for required in batch.get("prerequisites", []):
        found = next(((source_id, package) for source_id, package in all_closure
                      if source_id == required["source"]
                      and package["Package"] == required["name"]
                      and package["Architecture"] == required["architecture"]
                      and ("version" not in required or package["Version"] == required["version"])
                      and ("sha256" not in required or package["SHA256"] == required["sha256"])), None)
        required_key = package_key(*found) if found else "/".join((required["source"], required["name"],
                                                                    required.get("version", "unknown"),
                                                                    required["architecture"]))
        row = checkpoint["packages"].get(required_key)
        if (not found or not row
                or row.get("snapshot_id") != snapshots[required["source"]]["snapshot_id"]
                or row.get("deb_sha256") != found[1]["SHA256"]):
            raise PipelineError(f"batch prerequisite is not an exact checkpoint package: {required_key}")
        cached = work / "rpm-cache" / required["source"] / row["rpm_filename"]
        if (row.get("converter_sha256") != converter_hashes or not cached.is_file()
                or cached.is_symlink() or sha256(cached) != row.get("rpm_sha256_unsigned")):
            raise PipelineError(f"batch prerequisite has no verified unsigned RPM cache: {required_key}")
        stage_unsigned(cached, output / required["source"] / row["rpm_filename"],
                       row["rpm_sha256_unsigned"])
        prerequisite_keys.add(required_key)
    unique = {}
    for source_id, package in selected:
        unique[(source_id, package["Package"], package["Version"],
                package["Architecture"], package["SHA256"])] = (source_id, package)
    selected = list(unique.values())
    selected = [(source_id, package) for source_id, package in selected
                if package_key(source_id, package) not in prerequisite_keys]
    CANARY.validate_selection_consistency(selected, sources)
    limits = plan["limits"]
    if len(selected) > limits["packages"]:
        raise PipelineError(f"batch closure has {len(selected)} packages; cap is {limits['packages']}")
    total_bytes = sum(int(package["Size"]) for _, package in selected)
    if any(int(package["Size"]) <= 0 for _, package in selected):
        raise PipelineError("signed package index contains a nonpositive package size")
    normal_cap = int(limits["deb_bytes"])
    singleton_cap = int(limits.get("single_package_bytes", normal_cap))
    job_cap = int(limits.get("job_deb_bytes", singleton_cap))
    if singleton_cap < normal_cap or job_cap < singleton_cap:
        raise PipelineError("plan package and job caps are inconsistent")
    if any(int(package["Size"]) > singleton_cap for _, package in selected):
        raise PipelineError(f"package exceeds hard singleton cap {singleton_cap}")
    if total_bytes > normal_cap and (len(selected) != 1 or total_bytes > singleton_cap):
        raise PipelineError(f"batch closure is {total_bytes} DEB bytes; cap is {limits['deb_bytes']}")
    if total_bytes > job_cap:
        raise PipelineError(f"batch closure is {total_bytes} DEB bytes; job cap is {job_cap}")

    # Apply the same install-identity conflict gate to all prior checkpoint batches.
    combined = []
    for row in checkpoint["packages"].values():
        record = dict(row)
        record["Package"] = row["name"]
        record["Version"] = row["version"]
        record["Architecture"] = row["architecture"]
        record["SHA256"] = row["deb_sha256"]
        combined.append((row["source"], record))
    CANARY.validate_selection_consistency(combined + selected, sources)

    converted, resumed = 0, 0
    batch_keys = []
    for source_id, package in selected:
        key = package_key(source_id, package)
        batch_keys.append(key)
        snapshot_id = snapshots[source_id]["snapshot_id"]
        existing = checkpoint["packages"].get(key)
        rpm_dir = output / source_id
        cache_dir = work / "rpm-cache" / source_id
        _, rpm_version, rpm_release = APT.rpm_version(package["Version"])
        rpm_arch = arch if package["Architecture"] != "all" else "noarch"
        rpm_name = f"{package['Package']}-{rpm_version}-{rpm_release}.{rpm_arch}.rpm"
        rpm_path = rpm_dir / rpm_name
        cached_rpm = cache_dir / rpm_name
        if existing:
            if (existing["snapshot_id"] != snapshot_id
                    or existing["deb_sha256"] != package["SHA256"]):
                raise PipelineError(f"checkpoint package identity changed: {key}")
            if (existing.get("converter_sha256") == converter_hashes
                    and cached_rpm.is_file()
                    and sha256(cached_rpm) == existing["rpm_sha256_unsigned"]):
                stage_unsigned(cached_rpm, rpm_path, existing["rpm_sha256_unsigned"])
                resumed += 1
                continue

        source = sources[source_id]
        package_work = work / "convert" / source_id
        deb_path = package_work / "debs" / Path(package["Filename"]).name
        deb_path.parent.mkdir(parents=True, exist_ok=True)
        data = CANARY.fetch(f"{source['base_url'].rstrip('/')}/{package['Filename']}")
        if hashlib.sha256(data).hexdigest() != package["SHA256"]:
            raise PipelineError(f"{key}: DEB digest differs from signed index")
        deb_path.write_bytes(data)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached_rpm = APT.write_rpm(package, deb_path, cache_dir, package_work, arch)
        rpm_path = rpm_dir / cached_rpm.name
        rpm_sha = sha256(cached_rpm)
        stage_unsigned(cached_rpm, rpm_path, rpm_sha)
        row = {
            "source": source_id, "abi": source["abi"], "priority": source["priority"],
            "trust": source["trust"], "name": package["Package"],
            "version": package["Version"], "architecture": package["Architecture"],
            "deb_size": int(package["Size"]),
            "deb_sha256": package["SHA256"], "snapshot_id": snapshot_id,
            "converter_sha256": converter_hashes,
            "rpm_filename": rpm_path.name, "rpm_sha256_unsigned": rpm_sha,
            "batch_ids": sorted(set((existing or {}).get("batch_ids", [])) | {batch_id}),
            "dependencies": dependency_map.get(key, []),
        }
        checkpoint["packages"][key] = row
        atomic_json(checkpoint_path, checkpoint)
        converted += 1

    checkpoint["batches"][batch_id] = {
        "request_sha256": canonical_hash(batch),
        "package_keys": sorted({package_key(source_id, package) for source_id, package in all_closure}),
        "prerequisites": sorted(prerequisite_keys),
        "status": "complete", "deb_download_bytes": total_bytes,
    }
    atomic_json(checkpoint_path, checkpoint)
    manifest = {
        "schema": 1, "arch": arch, "source_registry": config["source_registry"],
        "verified_sources": verifications,
        "source_name_conflicts": CANARY.source_conflicts(indexes, sources),
        "package_count": len(checkpoint["packages"]),
        "deb_download_bytes": sum(int(row.get("deb_size", 0)) for row in checkpoint["packages"].values()),
        "packages": sorted(checkpoint["packages"].values(),
                           key=lambda row: (row["source"], row["name"], row["version"])),
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "source-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return {"batch": batch_id, "converted": converted, "resumed": resumed,
            "package_count": len(selected), "deb_download_bytes": total_bytes,
            "verified_sources": len(verifications), "prerequisites": len(prerequisite_keys),
            "checkpoint": str(checkpoint_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--plan", type=Path, default=ROOT / "config/termux-source-pipeline.json")
    parser.add_argument("--batch", required=True)
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), default="aarch64")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--roll-forward", action="store_true",
                        help="verify the new signed snapshots, then start a new checkpoint generation")
    parser.add_argument("--source-snapshot-dir", type=Path,
                        help="use the exact signed index pairs captured by planning")
    args = parser.parse_args()
    args.config = args.config.resolve()
    args.plan = args.plan.resolve()
    args.work = args.work.resolve()
    args.out = args.out.resolve()
    args.checkpoint = args.checkpoint.resolve()
    args.source_snapshot_dir = args.source_snapshot_dir.resolve() if args.source_snapshot_dir else None
    try:
        result = run_batch(args.config, args.plan, args.batch, args.arch,
                           args.work, args.out, args.checkpoint, args.roll_forward,
                           args.source_snapshot_dir)
    except (PipelineError, CANARY.CanaryError, APT.ConversionError, OSError,
            KeyError, ValueError, json.JSONDecodeError) as error:
        print(f"apt-source-pipeline: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
