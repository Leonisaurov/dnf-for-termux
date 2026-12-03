#!/usr/bin/env python3
"""Upload converted RPMs to non-latest GitHub Releases in bounded batches."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


MAX_ASSETS_PER_RELEASE = 900
MAX_ASSET_BYTES = 2 * 1024 * 1024 * 1024


class PublishError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def query_name(path: Path) -> str:
    result = subprocess.run(
        ["rpm", "-qp", "--qf", "%{NAME}", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise PublishError(f"cannot read package name from {path}: {result.stderr.strip()}")
    return result.stdout.strip()


def gh(args: list[str]) -> None:
    result = subprocess.run(["gh", *args], check=False)
    if result.returncode:
        raise PublishError(f"GitHub CLI command failed: gh {' '.join(args[:5])}")


def upload(args: argparse.Namespace) -> None:
    repository = args.repository
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise PublishError("repository must be in OWNER/REPO form")
    try:
        selection = json.loads(Path(args.selection).read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise PublishError(f"cannot read changed package selection: {error}") from error
    packages = {package["Package"]: package for package in selection}
    if len(packages) != len(selection):
        raise PublishError("changed package selection contains duplicate names")
    existing_assets: dict[str, dict[str, str]] = {}
    if args.existing_assets:
        try:
            existing = json.loads(Path(args.existing_assets).read_text())
            existing_assets = existing.get("by_package", {})
        except (OSError, json.JSONDecodeError, AttributeError) as error:
            raise PublishError(f"cannot read reusable asset metadata: {error}") from error
    if not isinstance(existing_assets, dict):
        raise PublishError("reusable asset metadata is not a package map")
    if set(existing_assets) - set(packages):
        raise PublishError("reusable asset metadata includes packages outside this selection")
    for name, asset in existing_assets.items():
        package = packages[name]
        expected_name_hash = hashlib.sha256(name.encode()).hexdigest()[:10]
        expected_filename = (
            f"pkg-{expected_name_hash}-{package['SHA256'][:20]}-{args.revision[:12]}.rpm"
        )
        if (
            asset.get("rpm_filename") != expected_filename
            or not re.fullmatch(r"[0-9a-f]{64}", asset.get("rpm_sha256", ""))
            or not asset.get("asset_url", "").startswith(
                f"https://github.com/{repository}/releases/download/"
            )
            or asset["asset_url"].rsplit("/", 1)[-1] != expected_filename
        ):
            raise PublishError(f"reusable asset metadata is invalid for package {name}")
    packages_to_upload = set(packages) - set(existing_assets)
    output_dir = Path(args.rpm_dir)
    rpm_by_name: dict[str, Path] = {}
    for rpm in sorted(output_dir.glob("*.rpm")):
        name = query_name(rpm)
        if name in rpm_by_name:
            raise PublishError(f"more than one converted RPM has package name {name}")
        rpm_by_name[name] = rpm
    if set(rpm_by_name) != packages_to_upload:
        missing = sorted(packages_to_upload - set(rpm_by_name))
        unexpected = sorted(set(rpm_by_name) - packages_to_upload)
        raise PublishError(
            f"RPM set does not match packages still needing upload; missing={missing[:10]}, "
            f"unexpected={unexpected[:10]}"
        )

    asset_dir = Path(args.asset_dir)
    asset_dir.mkdir(parents=True, exist_ok=True)
    prepared: list[tuple[str, Path, str, str]] = []
    for name in sorted(packages_to_upload):
        rpm = rpm_by_name[name]
        source_hash = packages[name]["SHA256"]
        name_hash = hashlib.sha256(name.encode()).hexdigest()[:10]
        asset_name = f"pkg-{name_hash}-{source_hash[:20]}-{args.revision[:12]}.rpm"
        asset_path = asset_dir / asset_name
        rpm.replace(asset_path)
        if asset_path.stat().st_size >= MAX_ASSET_BYTES:
            raise PublishError(
                f"{name} exceeds GitHub Releases' 2 GiB per-asset limit: {asset_path.stat().st_size} bytes"
            )
        rpm_hash = sha256(asset_path)
        prepared.append((name, asset_path, rpm_hash, asset_name))

    asset_urls: dict[str, dict[str, str]] = dict(existing_assets)
    checksum_urls: dict[str, str] = {
        asset["rpm_sha256"]: asset["asset_url"] for asset in existing_assets.values()
    }
    chunks = [prepared[index : index + MAX_ASSETS_PER_RELEASE]
              for index in range(0, len(prepared), MAX_ASSETS_PER_RELEASE)]
    for chunk_index, chunk in enumerate(chunks, start=1):
        tag = (
            f"dnf5-aarch64-{args.run_id}-{args.run_attempt}-"
            f"{chunk_index:03d}"
        )
        if not args.dry_run:
            gh(
                [
                    "api",
                    "--method",
                    "POST",
                    f"repos/{repository}/releases",
                    "-f",
                    f"tag_name={tag}",
                    "-f",
                    f"name=DNF for Termux package sync {args.run_id}.{args.run_attempt} ({chunk_index}/{len(chunks)})",
                    "-f",
                    f"target_commitish={args.commit}",
                    "-f",
                    "make_latest=false",
                ]
            )
            gh(
                [
                    "release",
                    "upload",
                    tag,
                    *[str(asset_path) for _, asset_path, _, _ in chunk],
                    "--repo",
                    repository,
                ]
            )
        for name, asset_path, rpm_hash, asset_name in chunk:
            url = (
                f"https://github.com/{repository}/releases/download/"
                f"{tag}/{asset_name}"
            )
            asset_urls[name] = {
                "asset_url": url,
                "rpm_sha256": rpm_hash,
                "rpm_filename": asset_name,
            }
            checksum_urls[rpm_hash] = url

    result_path = Path(args.output)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(
        json.dumps(
            {"by_package": asset_urls, "by_checksum": checksum_urls},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    print(
        f"Prepared {len(prepared)} new Release assets and reused {len(existing_assets)} "
        f"existing asset(s) in {len(chunks)} upload batch(es)"
        + (" (dry run; nothing uploaded)" if args.dry_run else "")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--selection", required=True)
    parser.add_argument("--rpm-dir", required=True)
    parser.add_argument("--asset-dir", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--existing-assets")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        upload(args)
    except (PublishError, OSError, KeyError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
