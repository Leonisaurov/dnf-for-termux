#!/usr/bin/env python3
"""Validate staged conversion job reports, allowing only exact known source 404s."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def identity(row: dict) -> tuple[str, str, str, str, str]:
    return (row["source"], row["name"], row["version"], row["architecture"], row["sha256"])


def verify(report: dict, allowed_404: set[tuple[str, str, str, str, str, str]]) -> dict:
    batches = int(report["batch_count"])
    completed = int(report["completed_batch_count"])
    failures = report.get("failed_batches", [])
    if int(report["failed_batch_count"]) != len(failures):
        raise ValueError("failed_batch_count does not match failed_batches")
    if completed + len(failures) != batches:
        raise ValueError("completed and failed batches do not account for the job")

    held = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for failure in failures:
        packages = failure.get("packages", [])
        if len(packages) != 1:
            raise ValueError("expected one exact source identity for a failed batch")
        package = packages[0]
        key = (*identity(package), failure.get("error", ""))
        if key not in allowed_404:
            raise ValueError("unapproved failed batch: " + json.dumps(failure, sort_keys=True))
        if failure.get("error_type") != "CanaryError" or "HTTP Error 404" not in failure.get("error", ""):
            raise ValueError("allowlisted source identity did not fail with the expected HTTP 404")
        if key in seen:
            raise ValueError("duplicate allowlisted failure")
        seen.add(key)
        held.append({
            "source": package["source"], "name": package["name"],
            "version": package["version"], "architecture": package["architecture"],
            "deb_sha256": package["sha256"], "batch_id": failure["batch_id"],
            "reason": "exact signed-index package URL returned HTTP 404",
            "error": failure["error"],
        })

    return {
        "job_id": report["job_id"],
        "batch_count": batches,
        "converted_batches": completed,
        "held_source_404_batches": len(held),
        "failed_unclassified_batches": 0,
        "all_batches_accounted_for": True,
        "held": held,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--allowed-404", required=True, type=Path,
                        help="JSON list of exact [source,name,version,arch,deb_sha256,error] rows")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text())
        allowed = {tuple(row) for row in json.loads(args.allowed_404.read_text())}
        result = verify(report, allowed)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(json.dumps(result, sort_keys=True))
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f"verify-apt-stage-job-results: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
