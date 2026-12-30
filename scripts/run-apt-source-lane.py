#!/usr/bin/env python3
"""Execute one bounded batch/job with lane-isolated work, output, and checkpoint."""
from __future__ import annotations

import argparse
import importlib.machinery
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANES = importlib.machinery.SourceFileLoader(
    "apt_source_lanes", str(ROOT / "scripts/build-apt-source-lanes.py")
).load_module()
PIPELINE = importlib.machinery.SourceFileLoader(
    "resume_apt_source_pipeline", str(ROOT / "scripts/resume-apt-source-pipeline.py")
).load_module()


def lane_schedule_path(manifest_path: Path, lane: dict) -> Path:
    name = lane.get("schedule_file", "")
    if Path(name).name != name or "\\" in name or not name.endswith(".json"):
        raise ValueError("lane schedule path is unsafe")
    parent = manifest_path.resolve().parent
    path = parent / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != parent:
        raise ValueError("lane schedule is missing or escapes its manifest directory")
    return path


def execute(manifest_path: Path, lane_id: str, arch: str, work_root: Path,
            out_root: Path, checkpoint_root: Path, batch_ids: list[str],
            config: Path | None = None,
            source_snapshot_dir: Path | None = None) -> list[dict]:
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("arch") != arch:
        raise ValueError("lane plan architecture differs from requested architecture")
    lane_id = LANES.safe_lane_id(lane_id)
    lane = next((row for row in manifest.get("lanes", []) if row.get("id") == lane_id), None)
    if lane is None:
        raise ValueError(f"lane is not present in plan manifest: {lane_id}")
    schedule_path = lane_schedule_path(manifest_path, lane)
    schedule = json.loads(schedule_path.read_text())
    if (schedule.get("arch") != arch or schedule.get("schedule_type") != "global-source-exact-conversion"
            or schedule.get("source_snapshots") != manifest.get("source_snapshots")
            or schedule.get("source_registry") != manifest.get("source_registry")
            or schedule.get("converter_identity_sha256") != manifest.get("converter_identity_sha256")
            or PIPELINE.canonical_hash(schedule) != lane.get("schedule_sha256")):
        raise ValueError("lane schedule provenance differs from its manifest")
    batches = {row["id"] for row in schedule.get("batches", [])}
    if any(batch_id not in batches for batch_id in batch_ids):
        raise ValueError("requested batch is absent from this lane schedule")
    work, output, checkpoint = LANES.lane_execution_paths(
        lane_id, work_root.resolve(), out_root.resolve(), checkpoint_root.resolve()
    )
    config = (config or ROOT / "config/termux-apt-sources.json").resolve()
    snapshot_kwargs = ({"source_snapshot_dir": source_snapshot_dir}
                       if source_snapshot_dir is not None else {})
    return [PIPELINE.run_batch(config, schedule_path, batch_id, arch,
                               work, output, checkpoint, **snapshot_kwargs)
            for batch_id in batch_ids]


def execute_resumable(manifest_path: Path, lane_id: str, arch: str, work_root: Path,
                      out_root: Path, checkpoint_root: Path, batch_ids: list[str],
                      config: Path | None = None,
                      source_snapshot_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Execute every selected batch and preserve independent successes after a blocker."""
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("arch") != arch:
        raise ValueError("lane plan architecture differs from requested architecture")
    lane_id = LANES.safe_lane_id(lane_id)
    lane = next((row for row in manifest.get("lanes", []) if row.get("id") == lane_id), None)
    if lane is None:
        raise ValueError(f"lane is not present in plan manifest: {lane_id}")
    schedule_path = lane_schedule_path(manifest_path, lane)
    schedule = json.loads(schedule_path.read_text())
    if (schedule.get("arch") != arch or schedule.get("schedule_type") != "global-source-exact-conversion"
            or schedule.get("source_snapshots") != manifest.get("source_snapshots")
            or schedule.get("source_registry") != manifest.get("source_registry")
            or schedule.get("converter_identity_sha256") != manifest.get("converter_identity_sha256")
            or PIPELINE.canonical_hash(schedule) != lane.get("schedule_sha256")):
        raise ValueError("lane schedule provenance differs from its manifest")
    batches = {row["id"]: row for row in schedule.get("batches", [])}
    if any(batch_id not in batches for batch_id in batch_ids):
        raise ValueError("requested batch is absent from this lane schedule")
    work, output, checkpoint = LANES.lane_execution_paths(
        lane_id, work_root.resolve(), out_root.resolve(), checkpoint_root.resolve()
    )
    config = (config or ROOT / "config/termux-apt-sources.json").resolve()
    snapshot_kwargs = ({"source_snapshot_dir": source_snapshot_dir}
                       if source_snapshot_dir is not None else {})
    original = PIPELINE.CANARY.source_packages
    verified = {}

    def verified_once(source_id, source, target_arch, config_dir,
                      snapshot_dir=None, require_existing_snapshot=False):
        key = (source_id, target_arch, str(Path(config_dir).resolve()),
               str(Path(snapshot_dir).resolve()) if snapshot_dir is not None else None,
               require_existing_snapshot)
        if key not in verified:
            if snapshot_dir is None:
                verified[key] = original(source_id, source, target_arch, config_dir)
            else:
                verified[key] = original(source_id, source, target_arch, config_dir,
                    snapshot_dir=snapshot_dir,
                    require_existing_snapshot=require_existing_snapshot)
        return verified[key]

    PIPELINE.CANARY.source_packages = verified_once
    successes, failures = [], []
    expected_errors = (PIPELINE.PipelineError, PIPELINE.CANARY.CanaryError,
                       PIPELINE.APT.ConversionError, OSError, KeyError, ValueError,
                       json.JSONDecodeError)
    try:
        for batch_id in batch_ids:
            try:
                result = PIPELINE.run_batch(config, schedule_path, batch_id, arch,
                                            work, output, checkpoint, **snapshot_kwargs)
            except expected_errors as error:
                failure = {"batch_id": batch_id, "error_type": type(error).__name__,
                           "error": str(error), "packages": batches[batch_id].get("packages", [])}
                failures.append(failure)
                print(json.dumps({"status": "failed", **failure}, sort_keys=True))
            else:
                successes.append(result)
                print(json.dumps(result, sort_keys=True))
    finally:
        PIPELINE.CANARY.source_packages = original
    return successes, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-manifest", type=Path, required=True)
    parser.add_argument("--lane-id", required=True)
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--batch-id")
    selector.add_argument("--job-id")
    selector.add_argument("--all-batches", action="store_true",
                          help="run every batch in dependency-first schedule order")
    parser.add_argument("--work-root", type=Path, required=True)
    parser.add_argument("--out-root", type=Path, required=True)
    parser.add_argument("--checkpoint-root", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--source-snapshot-dir", type=Path,
                        help="use the exact signed index pairs captured by inventory planning")
    parser.add_argument("--continue-on-batch-error", action="store_true")
    parser.add_argument("--failure-report", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.plan_manifest.read_text())
    lane_id = LANES.safe_lane_id(args.lane_id)
    lane = next((row for row in manifest.get("lanes", []) if row.get("id") == lane_id), None)
    if lane is None:
        raise SystemExit(f"lane is not present in plan manifest: {lane_id}")
    schedule = json.loads(lane_schedule_path(args.plan_manifest, lane).read_text())
    if args.job_id:
        jobs = {row["id"]: row for row in schedule.get("jobs", [])}
        if args.job_id not in jobs:
            raise SystemExit(f"unknown job for lane: {args.job_id}")
        batch_ids = jobs[args.job_id]["batch_ids"]
    elif args.all_batches:
        batch_ids = [row["id"] for row in schedule.get("batches", [])]
        if not batch_ids:
            raise SystemExit("schedule has no batches")
    else:
        batch_ids = [args.batch_id]
    if args.continue_on_batch_error:
        results, failures = execute_resumable(
            args.plan_manifest, lane_id, args.arch, args.work_root,
            args.out_root, args.checkpoint_root, batch_ids, args.config,
            args.source_snapshot_dir.resolve() if args.source_snapshot_dir else None
        )
        report = {"schema": 1, "arch": args.arch, "lane_id": lane_id,
                  "batch_count": len(batch_ids), "completed_batch_count": len(results),
                  "failed_batch_count": len(failures), "failed_batches": failures}
        if args.failure_report:
            path = args.failure_report.resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(json.dumps(report, sort_keys=True))
        if failures:
            return 1
    else:
        results = execute(args.plan_manifest, lane_id, args.arch, args.work_root,
                          args.out_root, args.checkpoint_root, batch_ids, args.config,
                          args.source_snapshot_dir.resolve() if args.source_snapshot_dir else None)
        for result in results:
            print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
