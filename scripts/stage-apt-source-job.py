#!/usr/bin/env python3
"""Build once, then stage one bounded job or batch from current signed APT indexes."""
from __future__ import annotations

import argparse
import importlib.machinery
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNER = importlib.machinery.SourceFileLoader(
    "apt_inventory_planner", str(ROOT / "scripts/plan-apt-source-inventory.py")
).load_module()
GLOBAL = importlib.machinery.SourceFileLoader(
    "apt_global_schedule", str(ROOT / "scripts/build-apt-source-global-schedule.py")
).load_module()
PIPELINE = PLANNER.PIPELINE


def memoize_verified_source_packages(canary) -> dict:
    """Pin each signed APT index once for one multi-batch staging invocation.

    The first call performs the existing key, InRelease and Packages digest
    checks. Later batches reuse those exact parsed bytes and verification
    records, so an immutable job does not fetch the same ten indexes 118 times.
    Package DEBs are still fetched and checked against the signed index by
    run_batch for each conversion.
    """
    original = canary.source_packages
    cache = {}

    def verified_once(source_id, source, arch, config_dir):
        key = (source_id, arch, str(Path(config_dir).resolve()))
        if key not in cache:
            cache[key] = original(source_id, source, arch, config_dir)
        return cache[key]

    canary.source_packages = verified_once
    return cache


def validate_saved_schedule(schedule: dict, arch: str, requested_limits: dict) -> None:
    if schedule.get("arch") != arch:
        raise SystemExit("saved schedule architecture differs; use a separate work directory")
    saved = schedule.get("limits", {})
    if saved != requested_limits:
        raise SystemExit(
            "saved schedule caps differ from requested caps; "
            f"saved={json.dumps(saved, sort_keys=True)} "
            f"requested={json.dumps(requested_limits, sort_keys=True)}; "
            "use a fresh work directory to create a different immutable schedule"
        )


def execute_batches(pipeline_module, config: Path, plan: Path, selected: list[str],
                    arch: str, work: Path, output: Path, checkpoint: Path,
                    roll_forward: bool = False,
                    continue_on_batch_error: bool = False) -> tuple[list[dict], list[dict]]:
    completed, failures = [], []
    expected_errors = (pipeline_module.PipelineError, pipeline_module.CANARY.CanaryError,
                       pipeline_module.APT.ConversionError, OSError, KeyError, ValueError,
                       json.JSONDecodeError)
    schedule = json.loads(plan.read_text())
    batches = {batch["id"]: batch for batch in schedule["batches"]}
    for batch_id in selected:
        try:
            result = pipeline_module.run_batch(
                config, plan, batch_id, arch, work, output, checkpoint, roll_forward,
            )
        except expected_errors as error:
            failure = {"batch_id": batch_id, "error_type": type(error).__name__,
                       "error": str(error), "packages": batches[batch_id].get("packages", [])}
            failures.append(failure)
            print(json.dumps({"status": "failed", **failure}, sort_keys=True))
            if not continue_on_batch_error:
                break
        else:
            completed.append(result)
            print(json.dumps(result, sort_keys=True))
    return completed, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--job-id")
    selector.add_argument("--batch-id")
    selector.add_argument("--list", action="store_true")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--max-packages", type=int, default=16)
    parser.add_argument("--max-deb-bytes", type=int, default=1048576)
    parser.add_argument("--max-single-package-bytes", type=int, default=8388608)
    parser.add_argument("--max-job-deb-bytes", type=int, default=67108864)
    parser.add_argument("--roll-forward", action="store_true",
                        help="verify current signed inputs and retain only exact checkpoint/cache identities")
    parser.add_argument("--continue-on-batch-error", action="store_true",
                        help="record an exact batch failure and continue independent scheduled batches")
    parser.add_argument("--failure-report", type=Path,
                        help="write the completed and failed batch ledger here")
    args = parser.parse_args()
    args.config = args.config.resolve()
    args.work = args.work.resolve()
    args.out = args.out.resolve()
    args.checkpoint = args.checkpoint.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    schedule_path = args.work / f"global-schedule-{args.arch}.json"

    if not schedule_path.is_file():
        inventory = PLANNER.plan_inventory(
            args.config, args.arch, args.max_packages, args.max_deb_bytes,
            args.checkpoint, args.work / "rpm-cache",
            args.max_single_package_bytes, args.max_job_deb_bytes,
        )
        schedule = GLOBAL.build_global_schedule(inventory)
        PIPELINE.atomic_json(schedule_path, schedule)
        print(f"saved schedule: {schedule_path}")
    schedule = json.loads(schedule_path.read_text())
    validate_saved_schedule(schedule, args.arch, {
        "packages": args.max_packages,
        "deb_bytes": args.max_deb_bytes,
        "single_package_bytes": args.max_single_package_bytes,
        "job_deb_bytes": args.max_job_deb_bytes,
    })
    if args.list:
        print(json.dumps({"totals": schedule["totals"], "jobs": schedule["jobs"]}, sort_keys=True))
        return 0

    batches = {batch["id"]: batch for batch in schedule["batches"]}
    if args.batch_id:
        if args.batch_id not in batches:
            raise SystemExit(f"unknown scheduled batch: {args.batch_id}")
        selected = [args.batch_id]
    else:
        jobs = {job["id"]: job for job in schedule["jobs"]}
        if args.job_id not in jobs:
            raise SystemExit(f"unknown scheduled job: {args.job_id}")
        selected = jobs[args.job_id]["batch_ids"]

    PIPELINE_MODULE = importlib.machinery.SourceFileLoader(
        "resume_apt_source_pipeline", str(ROOT / "scripts/resume-apt-source-pipeline.py")
    ).load_module()
    verified_indexes = memoize_verified_source_packages(PIPELINE_MODULE.CANARY)
    completed, failures = execute_batches(
        PIPELINE_MODULE, args.config, schedule_path, selected, args.arch,
        args.work, args.out, args.checkpoint, args.roll_forward,
        args.continue_on_batch_error,
    )
    if args.failure_report:
        report_path = args.failure_report.resolve()
        PIPELINE.atomic_json(report_path, {"schema": 1, "arch": args.arch,
                                           "job_id": args.job_id,
                                           "batch_count": len(selected),
                                           "completed_batch_count": len(completed),
                                           "failed_batch_count": len(failures),
                                           "completed_batches": [row["batch"] for row in completed],
                                           "failed_batches": failures})
    if args.job_id:
        print(json.dumps({"job_id": args.job_id,
                          "signed_indexes_verified_once": len(verified_indexes),
                          "batch_count": len(selected),
                          "completed_batch_count": len(completed),
                          "failed_batch_count": len(failures)}, sort_keys=True))
    return 1 if failures and not args.continue_on_batch_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
