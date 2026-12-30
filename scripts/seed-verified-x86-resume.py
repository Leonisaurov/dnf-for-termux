#!/usr/bin/env python3
"""Verify an exact signed x86 catalog checkpoint/cache and seed new lanes."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = importlib.machinery.SourceFileLoader(
    "resume_apt_source_pipeline", str(ROOT / "scripts/resume-apt-source-pipeline.py")
).load_module()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_key(row: dict) -> str:
    return "/".join((row["source"], row["name"], row["version"], row["architecture"]))


def conversion_key(row: dict, converter: dict) -> str:
    identity = {
        "source": row["source"], "name": row["name"], "version": row["version"],
        "architecture": row["architecture"], "sha256": row["deb_sha256"],
        "deb_size": int(row["deb_size"]),
        "converter_sha256": PIPELINE.canonical_hash(converter),
    }
    return PIPELINE.canonical_hash(identity)


def verify_and_merge(state: Path, cache: Path, signed: Path, rpm_db: Path,
                     expected_fpr: str, expected_count: int, out: Path) -> dict:
    manifest_path = signed / "source-manifest-signed.json"
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("arch") != "x86_64" or manifest.get("package_count") != expected_count:
        raise ValueError("prior signed manifest architecture or package count differs from pin")
    if len(manifest.get("packages", [])) != expected_count:
        raise ValueError("prior signed manifest package rows are incomplete")
    key_path = signed / "x86-catalog-public.asc"
    fprs = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(key_path)],
                          capture_output=True, text=True, check=True).stdout
    actual_fpr = next((line.split(":")[9] for line in fprs.splitlines()
                       if line.startswith("fpr:")), "")
    if actual_fpr != expected_fpr:
        raise ValueError("prior signed catalog public key fingerprint differs from pin")
    signature = manifest_path.with_name(manifest_path.name + ".asc")
    subprocess.run(["gpg", "--batch", "--verify", str(signature), str(manifest_path)], check=True)
    rpm_db.mkdir(parents=True, exist_ok=True)
    subprocess.run(["rpm", "--dbpath", str(rpm_db), "--initdb"], check=True)
    subprocess.run(["rpm", "--dbpath", str(rpm_db), "--import", str(key_path)], check=True)

    checkpoint_rows: dict[str, dict] = {}
    checkpoint_paths = sorted(state.glob("checkpoint-*.json"))
    if not checkpoint_paths:
        raise ValueError("prior state artifact contains no lane checkpoints")
    for path in checkpoint_paths:
        checkpoint = json.loads(path.read_text())
        if (checkpoint.get("arch") != "x86_64"
                or checkpoint.get("source_registry") != manifest.get("source_registry")
                or checkpoint.get("converter_sha256") != manifest.get("converter_identity")
                or checkpoint.get("source_snapshots") != manifest.get("source_snapshots")):
            raise ValueError(f"prior checkpoint provenance differs from signed manifest: {path.name}")
        for key, row in checkpoint.get("packages", {}).items():
            if key != package_key(row):
                raise ValueError(f"prior checkpoint package key is malformed: {key}")
            existing = checkpoint_rows.get(key)
            if existing:
                for field in ("deb_sha256", "rpm_filename", "rpm_sha256_unsigned",
                              "converter_sha256", "snapshot_id"):
                    if existing.get(field) != row.get(field):
                        raise ValueError(f"duplicate checkpoint rows differ for {key}: {field}")
                row = {**existing, "batch_ids": sorted(set(existing.get("batch_ids", []))
                                                        | set(row.get("batch_ids", [])))}
            checkpoint_rows[key] = row

    merged: dict[str, dict] = {}
    copied: dict[str, str] = {}
    signed_rows = set()
    for row in manifest["packages"]:
        key = package_key(row)
        if key in signed_rows:
            raise ValueError(f"duplicate signed package identity: {key}")
        signed_rows.add(key)
        saved = checkpoint_rows.get(key)
        if not saved:
            raise ValueError(f"signed package has no matching exact checkpoint row: {key}")
        if (saved.get("deb_sha256") != row.get("deb_sha256")
                or saved.get("rpm_filename") != row.get("rpm_filename")
                or saved.get("rpm_sha256_unsigned") != row.get("rpm_sha256_unsigned")
                or saved.get("converter_sha256") != manifest.get("converter_identity")):
            raise ValueError(f"signed package and checkpoint disagree: {key}")
        lane = row.get("qualification_lane")
        if not lane or Path(lane).name != lane:
            raise ValueError(f"signed manifest lane is missing or unsafe: {key}")
        signed_rpm = signed / lane / row["source"] / row["rpm_filename"]
        unsigned_rpm = cache / lane / row["source"] / row["rpm_filename"]
        if (not signed_rpm.is_file() or signed_rpm.is_symlink()
                or sha256(signed_rpm) != row.get("rpm_sha256_signed")
                or signed_rpm.stat().st_size != row.get("rpm_size_signed")):
            raise ValueError(f"prior signed RPM digest/size mismatch: {key}")
        if (not unsigned_rpm.is_file() or unsigned_rpm.is_symlink()
                or sha256(unsigned_rpm) != row.get("rpm_sha256_unsigned")
                or sha256(unsigned_rpm) != saved.get("rpm_sha256_unsigned")):
            raise ValueError(f"prior unsigned RPM cache digest mismatch: {key}")
        verification = subprocess.run(["rpm", "--dbpath", str(rpm_db), "-K", str(signed_rpm)],
                                      capture_output=True, text=True, check=False)
        if verification.returncode or "signatures OK" not in (verification.stdout + verification.stderr):
            raise ValueError(f"prior signed RPM verification failed: {key}: "
                             + (verification.stdout + verification.stderr).strip())
        target = out / "cache" / row["source"] / row["rpm_filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = row["rpm_sha256_unsigned"]
        if str(target) in copied:
            if copied[str(target)] != digest:
                raise ValueError(f"prior cache target collision: {target}")
        else:
            shutil.copyfile(unsigned_rpm, target)
            copied[str(target)] = digest
        merged[key] = saved

    if len(merged) != expected_count:
        raise ValueError(f"verified prior row count differs: {len(merged)} != {expected_count}")
    result = {
        "schema": 1, "arch": "x86_64", "source_registry": manifest["source_registry"],
        "plan_sha256": "", "converter_sha256": manifest["converter_identity"],
        "source_snapshots": manifest["source_snapshots"], "packages": merged,
        "batches": {}, "generation": 1,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "prior-checkpoint.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return {"verified_prior_packages": len(merged), "signature_checked_rpms": len(merged),
            "cache_files_copied": len(copied), "signer_fingerprint": actual_fpr}


def seed_lanes(inventory_path: Path, lane_manifest_path: Path, lanes_dir: Path,
               prior_checkpoint_path: Path, prior_cache: Path,
               work_root: Path, checkpoint_root: Path) -> dict:
    inventory = json.loads(inventory_path.read_text())
    manifest = json.loads(lane_manifest_path.read_text())
    prior = json.loads(prior_checkpoint_path.read_text())
    if (inventory.get("arch") != "x86_64" or prior.get("arch") != "x86_64"
            or inventory.get("source_registry") != prior.get("source_registry")):
        raise ValueError("prior checkpoint does not match current signed source registry/architecture")
    prior_packages = prior["packages"]
    converter = inventory["converter_identity"]
    converter_compatible = converter == prior.get("converter_sha256")
    # A source package may still be present under the same signed identity after
    # verifier/tooling changes. Keep it in the plan, but never copy its old RPM
    # bytes under a new converter identity. The lane runner will rebuild it.
    source_identity_keys = {
        conversion_key(row, converter): (key, row) for key, row in prior_packages.items()
    }
    prior_keys = source_identity_keys if converter_compatible else {}
    reused_global = set()
    snapshot_rebound = set()
    lane_reports = []
    for lane in manifest.get("lanes", []):
        lane_id = lane["id"]
        schedule_path = lanes_dir / lane["schedule_file"]
        schedule = json.loads(schedule_path.read_text())
        wanted = set(lane.get("conversion_keys", []))
        packages = {}
        for conversion in sorted(wanted & prior_keys.keys()):
            key, old_row = prior_keys[conversion]
            if old_row.get("source") not in inventory.get("pipeline_source_snapshots", {}):
                raise ValueError(f"prior package source is absent from current signed index: {key}")
            current_snapshot = inventory["pipeline_source_snapshots"][old_row["source"]]
            if not isinstance(current_snapshot, dict) or not current_snapshot.get("snapshot_id"):
                raise ValueError(f"current signed source snapshot is malformed: {old_row['source']}")
            row = {**old_row, "snapshot_id": current_snapshot["snapshot_id"]}
            if old_row.get("snapshot_id") != row["snapshot_id"]:
                snapshot_rebound.add(key)
            cached = prior_cache / row["source"] / row["rpm_filename"]
            if not cached.is_file() or cached.is_symlink() or sha256(cached) != row["rpm_sha256_unsigned"]:
                raise ValueError(f"verified lane cache is absent or changed: {key}")
            target = work_root / lane_id / "rpm-cache" / row["source"] / row["rpm_filename"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cached, target)
            packages[key] = row
            reused_global.add(conversion)
        checkpoint = {
            "schema": 1, "arch": "x86_64", "source_registry": inventory["source_registry"],
            "plan_sha256": PIPELINE.canonical_hash(schedule),
            "converter_sha256": converter,
            "source_snapshots": inventory["pipeline_source_snapshots"],
            "packages": packages, "batches": {}, "generation": int(prior.get("generation", 0)) + 1,
        }
        checkpoint_root.mkdir(parents=True, exist_ok=True)
        (checkpoint_root / f"{lane_id}.json").write_text(
            json.dumps(checkpoint, indent=2, sort_keys=True) + "\n")
        lane_reports.append({"lane_id": lane_id, "reused_package_count": len(packages)})
    inventory_prior = set(inventory.get("verified_prior_conversion_keys", []))
    selected_lane_keys = {conversion for lane in manifest.get("lanes", [])
                          for conversion in lane.get("conversion_keys", [])}
    selected_source_matches = selected_lane_keys & set(source_identity_keys)
    expected_current = selected_lane_keys & set(prior_keys)
    if converter_compatible and not expected_current.issubset(inventory_prior):
        raise ValueError("selected lane references prior cache keys absent from the verified current inventory")
    if not expected_current.issubset(reused_global):
        raise ValueError(f"selected lane prior reuse mismatch: {len(expected_current-reused_global)} missing")
    if reused_global != expected_current:
        raise ValueError(f"seeded lane prior reuse differs from exact selected keys: "
                         f"{len(reused_global-expected_current)} unexpected")
    report = {"prior_source_identity_matches_selected": len(selected_source_matches),
              "prior_verified_conversion_keys": len(expected_current),
              "prior_source_matches_rebuild_required": len(selected_source_matches - expected_current),
              "prior_converter_identity_compatible": converter_compatible,
              "all_inventory_prior_keys": len(inventory_prior),
              "unselected_inventory_prior_keys": len(inventory_prior - selected_lane_keys),
              "lane_package_references_reused": sum(x["reused_package_count"] for x in lane_reports),
              "source_snapshot_rebound_rows": len(snapshot_rebound),
              "lanes_seeded": len(lane_reports), "lanes": lane_reports}
    print(json.dumps(report, sort_keys=True))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--state", type=Path, required=True)
    verify.add_argument("--cache", type=Path, required=True)
    verify.add_argument("--signed", type=Path, required=True)
    verify.add_argument("--rpm-db", type=Path, required=True)
    verify.add_argument("--expected-fingerprint", required=True)
    verify.add_argument("--expected-count", type=int, required=True)
    verify.add_argument("--output", type=Path, required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--inventory", type=Path, required=True)
    seed.add_argument("--lane-manifest", type=Path, required=True)
    seed.add_argument("--lanes-dir", type=Path, required=True)
    seed.add_argument("--prior-checkpoint", type=Path, required=True)
    seed.add_argument("--prior-cache", type=Path, required=True)
    seed.add_argument("--work-root", type=Path, required=True)
    seed.add_argument("--checkpoint-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "verify":
        print(json.dumps(verify_and_merge(args.state, args.cache, args.signed, args.rpm_db,
            args.expected_fingerprint, args.expected_count, args.output), sort_keys=True))
    else:
        seed_lanes(args.inventory, args.lane_manifest, args.lanes_dir,
                   args.prior_checkpoint, args.prior_cache, args.work_root, args.checkpoint_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
