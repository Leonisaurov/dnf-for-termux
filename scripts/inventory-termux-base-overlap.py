#!/usr/bin/env python3
"""Inventory DPKG/RPM/source identities without claiming payload equivalence.

Inputs are exported from the exact Bionic guest, live verified signed-source
indexes, and an independently signature-verified historical catalog manifest.
Every per-package row is inventory evidence only; exact RPM payload safety
requires the separate path/hash planner and runtime transaction qualification.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path


def tsv(path: Path, expected_fields: int) -> list[list[str]]:
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != expected_fields:
            raise ValueError(f"{path}:{number}: expected {expected_fields} TSV fields")
        rows.append(fields)
    return rows


def safe_path(value: str, where: str) -> str:
    if not value.startswith("/") or ".." in Path(value).parts:
        raise ValueError(f"unsafe absolute path in {where}: {value!r}")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dpkg-packages", required=True)
    parser.add_argument("--dpkg-files", required=True)
    parser.add_argument("--rpm-packages", required=True)
    parser.add_argument("--rpm-files", required=True)
    parser.add_argument("--signed-indexes", required=True)
    parser.add_argument("--prior-manifest", required=True)
    parser.add_argument("--prior-manifest-sha256", required=True)
    parser.add_argument("--expected-prior-package-count", required=True, type=int)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    dpkg_rows = tsv(Path(args.dpkg_packages), 4)
    dpkg_file_rows = tsv(Path(args.dpkg_files), 5)
    rpm_rows = tsv(Path(args.rpm_packages), 5)
    rpm_file_rows = tsv(Path(args.rpm_files), 2)
    signed = json.loads(Path(args.signed_indexes).read_text())
    prior_path = Path(args.prior_manifest)
    prior_bytes = prior_path.read_bytes()
    prior_sha = hashlib.sha256(prior_bytes).hexdigest()
    if prior_sha != args.prior_manifest_sha256.lower():
        raise ValueError("historical signed manifest bytes do not match the workflow pin")
    prior = json.loads(prior_bytes)
    if prior.get("arch") != "x86_64" or prior.get("package_count") != len(prior.get("packages", [])):
        raise ValueError("historical signed manifest architecture/package count is invalid")
    if prior.get("package_count") != args.expected_prior_package_count:
        raise ValueError("historical signed manifest row count differs from the workflow pin")
    if prior.get("source_registry") != signed.get("source_registry"):
        raise ValueError("historical catalog and current APT config source registry pins differ")

    source_results = signed.get("source_results", [])
    if signed.get("architecture") != "x86_64":
        raise ValueError("signed source inventory architecture is not x86_64")
    verified_sources = {row["source"]: row for row in source_results if row.get("state") == "verified"}
    coverage_complete = bool(signed.get("metadata_coverage_complete"))
    current_candidates: dict[str, list[dict]] = defaultdict(list)
    for source_id, source in verified_sources.items():
        for package in source.get("packages", []):
            record = dict(package)
            record["source"] = source_id
            record["source_key_fingerprint"] = source["key_fingerprint"]
            record["inrelease_sha256"] = source["inrelease_sha256"]
            record["index_sha256"] = source["index_sha256"]
            current_candidates[record["name"]].append(record)

    rpm_owners: dict[str, set[str]] = defaultdict(set)
    for nevra, path in rpm_file_rows:
        rpm_owners[safe_path(path, "RPM file list")].add(nevra)
    dpkg_files: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for name, version, arch, path, kind in dpkg_file_rows:
        dpkg_files[(name, version, arch)].append({"path": safe_path(path, "DPKG file list"), "type": kind})
    rpm_by_name: dict[str, list[dict[str, str]]] = defaultdict(list)
    for name, epoch, version, release, arch in rpm_rows:
        rpm_by_name[name].append({"epoch": epoch, "version": version,
                                  "release": release, "architecture": arch})

    prior_rows = prior.get("packages", [])
    result_packages = []
    for name, version, arch, status in dpkg_rows:
        key = (name, version, arch)
        installed_files = dpkg_files.get(key, [])
        current_by_name = current_candidates.get(name, [])
        exact = [r for r in current_by_name
                 if r["version"] == version and r["architecture"] == arch]
        exact_hashes = sorted({r["sha256"] for r in exact})
        prior_exact = [r for r in prior_rows
                       if r.get("name") == name and r.get("version") == version
                       and r.get("architecture") == arch]
        matching_prior = [r for r in prior_exact if any(
            r.get("source") == current.get("source") and
            r.get("deb_sha256", "").lower() == current.get("sha256", "").lower()
            for current in exact
        )]
        overlaps = []
        for item in installed_files:
            owners = sorted(rpm_owners.get(item["path"], set()))
            if owners:
                overlaps.append({"path": item["path"], "dpkg_type": item["type"], "rpm_owners": owners})
        non_directory_overlaps = [o for o in overlaps if o["dpkg_type"] != "directory"]
        directory_overlaps = [o for o in overlaps if o["dpkg_type"] == "directory"]
        same_name_rpms = rpm_by_name.get(name, [])

        if status != "install ok installed":
            classification = "dpkg_not_fully_installed"
        elif len(exact_hashes) > 1:
            classification = "ambiguous_signed_source_digest"
        elif not exact:
            if current_by_name:
                classification = "signed_source_version_or_architecture_drift"
            elif coverage_complete:
                classification = "absent_from_verified_signed_sources"
            else:
                classification = "no_match_in_verified_sources_coverage_incomplete"
        elif same_name_rpms:
            classification = "same_package_name_already_in_rpm_db"
        elif non_directory_overlaps:
            classification = "non_directory_rpm_path_overlap_requires_review"
        elif directory_overlaps:
            classification = "exact_signed_identity_shared_directory_overlap_requires_payload_check"
        else:
            classification = "candidate_for_exact_payload_validation"

        result_packages.append({
            "name": name, "version": version, "architecture": arch, "dpkg_status": status,
            "classification": classification,
            "payload_equivalence_verified": False,
            "current_signed_source_matches": exact,
            "current_signed_source_hash_count": len(exact_hashes),
            "current_signed_source_name_candidates": [
                {"source": r["source"], "version": r["version"], "architecture": r["architecture"],
                 "sha256": r["sha256"]} for r in current_by_name[:10]
            ],
            "historical_catalog_exact_identity_count": len(prior_exact),
            "historical_catalog_source_digest_matches_current": len(matching_prior),
            "same_name_rpm_records": same_name_rpms,
            "dpkg_file_count": len(installed_files),
            "rpm_owned_path_overlap_count": len(overlaps),
            "non_directory_rpm_path_overlap_count": len(non_directory_overlaps),
            "directory_rpm_path_overlap_count": len(directory_overlaps),
            "rpm_owned_path_overlap_examples": overlaps[:20],
        })

    counts: dict[str, int] = defaultdict(int)
    for row in result_packages:
        counts[row["classification"]] += 1
    summary = {
        "schema": 1,
        "architecture": "x86_64",
        "source_registry": signed.get("source_registry"),
        "signed_metadata_coverage_complete": coverage_complete,
        "configured_source_count": signed.get("configured_source_count"),
        "verified_source_count": signed.get("verified_source_count"),
        "source_results": [{"source": s.get("source"), "state": s.get("state"),
                            "package_count": s.get("package_count"),
                            "key_fingerprint": s.get("key_fingerprint"),
                            "inrelease_sha256": s.get("inrelease_sha256"),
                            "index_sha256": s.get("index_sha256"),
                            "error": s.get("error")} for s in source_results],
        "historical_catalog": {
            "manifest_sha256": prior_sha,
            "package_count": prior.get("package_count"),
            "source_registry": prior.get("source_registry"),
            "signature_verified_by_workflow": True,
        },
        "inventory_counts": {
            "dpkg_package_records": len(dpkg_rows),
            "dpkg_file_rows": len(dpkg_file_rows),
            "rpm_package_records": len(rpm_rows),
            "rpm_file_rows": len(rpm_file_rows),
            "joined_dpkg_packages": len(result_packages),
            "classification_counts": dict(sorted(counts.items())),
        },
        "payload_equivalence_verified": False,
        "packages": result_packages,
    }
    Path(args.output).write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    print(f"DPKG records: {len(dpkg_rows)}; DPKG file rows: {len(dpkg_file_rows)}")
    print(f"RPM records: {len(rpm_rows)}; RPM file rows: {len(rpm_file_rows)}")
    print(f"verified signed source indexes: {signed.get('verified_source_count')}/{signed.get('configured_source_count')}")
    print(f"historical signed catalog rows: {prior.get('package_count')} (manifest sha256 {prior_sha})")
    for status, count in sorted(counts.items()):
        print(f"{status}: {count}")
    print("payload equivalence: not claimed by identity inventory")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"base overlap inventory failed closed: {error}", file=sys.stderr)
        raise SystemExit(1)
