#!/usr/bin/env python3
"""Filter staged output and export bounded new-package RPM/cache tranches."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys


class TrancheError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identity(row: dict) -> tuple:
    return (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])


def checked_rpm(root: Path, source: str, filename: str) -> Path:
    if PurePosixPath(source).name != source:
        raise TrancheError(f"unsafe source directory: {source}")
    if PurePosixPath(filename).name != filename or filename in {"", ".", ".."}:
        raise TrancheError(f"unsafe RPM filename: {filename}")
    path = root / source / filename
    if path.is_symlink() or not path.is_file():
        raise TrancheError(f"missing or unsafe staged RPM: {path}")
    return path


def filter_manifest(manifest_path: Path, output_root: Path) -> dict:
    manifest = json.loads(manifest_path.read_text())
    actual = {}
    for path in output_root.glob("termux-*/*.rpm"):
        key = (path.parent.name, path.name)
        if key in actual:
            raise TrancheError(f"duplicate staged RPM path: {key}")
        actual[key] = path
    selected = [row for row in manifest.get("packages", [])
                if (row["source"], row["rpm_filename"]) in actual]
    identities = [identity(row) for row in selected]
    if len(identities) != len(set(identities)):
        raise TrancheError("current staged manifest contains duplicate source-qualified identities")
    expected_paths = {(row["source"], row["rpm_filename"]) for row in selected}
    if expected_paths != set(actual):
        extra = sorted(set(actual) - expected_paths)
        missing = sorted(expected_paths - set(actual))
        raise TrancheError(f"staged RPMs do not exactly match checkpoint rows; extra={extra}, missing={missing}")
    manifest["packages"] = selected
    manifest["package_count"] = len(selected)
    manifest["deb_download_bytes"] = sum(int(row.get("deb_size", 0)) for row in selected)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def write_sums(root: Path) -> None:
    paths = sorted(path for path in root.rglob("*") if path.is_file() and path.name != "SHA256SUMS")
    (root / "SHA256SUMS").write_text("".join(f"{sha256(path)}  {path.relative_to(root)}\n" for path in paths))


def export(args: argparse.Namespace) -> dict:
    current = json.loads(args.manifest.read_text())
    previous = json.loads(args.previous_manifest.read_text())
    checkpoint = json.loads(args.checkpoint.read_text())
    schedule = json.loads(args.schedule.read_text())
    old = {identity(row) for row in previous["packages"]}
    selected_jobs = {job["id"] for job in schedule["jobs"][:3]}
    batch_to_job = {batch_id: job["id"] for job in schedule["jobs"][:3]
                    for batch_id in job["batch_ids"]}
    by_checkpoint_key = checkpoint.get("packages", {})
    groups = {job_id: [] for job_id in sorted(selected_jobs)}
    for row in current["packages"]:
        if identity(row) in old:
            continue
        key = "/".join((row["source"], row["name"], row["version"], row["architecture"]))
        saved = by_checkpoint_key.get(key)
        if not saved:
            raise TrancheError(f"new manifest row is missing checkpoint identity: {key}")
        jobs = sorted({batch_to_job[batch] for batch in saved.get("batch_ids", [])
                       if batch in batch_to_job})
        if not jobs:
            raise TrancheError(f"new manifest row is not assigned to a selected job: {key}")
        row_copy = dict(row)
        row_copy["job_id"] = jobs[0]
        unsigned = checked_rpm(args.cache_root, row["source"], saved["rpm_filename"])
        signed = checked_rpm(args.output_root, row["source"], row["rpm_filename"])
        if sha256(unsigned) != saved.get("rpm_sha256_unsigned"):
            raise TrancheError(f"unsigned cache digest mismatch while exporting: {key}")
        if sha256(signed) != row.get("rpm_sha256_signed"):
            raise TrancheError(f"signed output digest mismatch while exporting: {key}")
        row_copy["rpm_sha256_unsigned"] = saved["rpm_sha256_unsigned"]
        row_copy["rpm_size_unsigned"] = unsigned.stat().st_size
        groups[jobs[0]].append((row_copy, unsigned, signed))

    args.export_root.mkdir(parents=True, exist_ok=True)
    size_reports = {}
    for job_id, packages in groups.items():
        for kind in ("cache", "signed"):
            root = args.export_root / f"{job_id}-{kind}"
            root.mkdir(parents=True, exist_ok=True)
            rows = []
            for row, unsigned, signed in packages:
                source = row["source"]
                path = unsigned if kind == "cache" else signed
                destination = root / source / path.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
                rows.append({key: value for key, value in row.items() if key not in {"dependencies"}})
            (root / "tranche-manifest.json").write_text(
                json.dumps({"schema": 1, "job_id": job_id, "kind": kind,
                            "package_count": len(rows), "packages": rows},
                           indent=2, sort_keys=True) + "\n"
            )
            write_sums(root)
            size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
            size_reports[f"{job_id}-{kind}"] = size
            if size > 190 * 1024 * 1024:
                raise TrancheError(f"{job_id} {kind} tranche exceeds 190 MiB: {size}")

    repo_metadata = args.export_root / "repo-metadata"
    for source_root in args.output_root.glob("termux-*"):
        repodata = source_root / "repodata"
        if not repodata.is_dir():
            continue
        destination = repo_metadata / source_root.name / "repodata"
        shutil.copytree(repodata, destination, dirs_exist_ok=True)

    state = {
        "schema": 1, "arch": current["arch"], "source_registry": current["source_registry"],
        "converter_sha256": checkpoint["converter_sha256"],
        "current_source_snapshots": checkpoint["source_snapshots"],
        "prior_artifact": json.loads(args.prior_artifact.read_text()),
        "prior_package_count": len(previous["packages"]),
        "prior_manifest_sha256": sha256(args.previous_manifest),
        "checkpoint_sha256": sha256(args.checkpoint),
        "schedule_sha256": sha256(args.schedule),
        "signed_delta_manifest_sha256": sha256(args.manifest),
        "new_packages": [row for packages in groups.values() for row, _unsigned, _signed in packages],
        "selected_jobs": schedule["jobs"][:3], "tranche_sizes_bytes": size_reports,
        "repo_metadata_sha256": {
            str(path.relative_to(repo_metadata)): sha256(path)
            for path in sorted(repo_metadata.rglob("*")) if path.is_file()
        } if repo_metadata.exists() else {},
    }
    (args.export_root / "state.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    write_sums(args.export_root)
    return {"new_distinct_packages": sum(map(len, groups.values())),
            "packages_by_job": {job: len(rows) for job, rows in groups.items()},
            "tranche_sizes_bytes": size_reports,
            "state_size_bytes": (args.export_root / "state.json").stat().st_size}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    filt = sub.add_parser("filter-manifest")
    filt.add_argument("--manifest", type=Path, required=True)
    filt.add_argument("--output-root", type=Path, required=True)
    pack = sub.add_parser("export-tranches")
    pack.add_argument("--manifest", type=Path, required=True)
    pack.add_argument("--previous-manifest", type=Path, required=True)
    pack.add_argument("--checkpoint", type=Path, required=True)
    pack.add_argument("--schedule", type=Path, required=True)
    pack.add_argument("--cache-root", type=Path, required=True)
    pack.add_argument("--output-root", type=Path, required=True)
    pack.add_argument("--prior-artifact", type=Path, required=True)
    pack.add_argument("--export-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "filter-manifest":
            result = filter_manifest(args.manifest.resolve(), args.output_root.resolve())
            print(json.dumps({"staged_manifest_packages": result["package_count"]}, sort_keys=True))
        else:
            print(json.dumps(export(args), sort_keys=True))
    except (OSError, KeyError, ValueError, json.JSONDecodeError, TrancheError) as error:
        print(f"package-apt-source-tranches: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
