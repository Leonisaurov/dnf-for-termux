#!/usr/bin/env python3
"""Remove old, unreferenced RPM assets after repository metadata is published."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlparse


class PruneError(RuntimeError):
    pass


def catalog_asset_urls(path: Path, repository: str) -> set[str]:
    """Read supported catalog layouts and validate every retained asset reference."""
    try:
        catalog = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise PruneError(f"cannot read catalog {path}: {error}") from error
    rows = []
    if isinstance(catalog.get("packages"), dict):
        rows.extend(catalog["packages"].values())
    elif isinstance(catalog.get("packages_by_identity"), dict):
        rows.extend(catalog["packages_by_identity"].values())
    else:
        raise PruneError(f"unsupported or missing package map in {path}")
    referenced = set()
    for row in rows:
        if not isinstance(row, dict):
            raise PruneError(f"malformed package record in {path}")
        asset_url = row.get("asset_url")
        if not asset_url and isinstance(row.get("asset"), dict):
            asset_url = row["asset"].get("asset_url")
        if not asset_url:
            raise PruneError(f"package record in {path} has no published asset_url")
        parsed = urlparse(asset_url)
        expected_prefix = f"/{repository}/releases/download/"
        if parsed.scheme != "https" or parsed.netloc != "github.com" or not parsed.path.startswith(expected_prefix):
            raise PruneError(f"asset URL is outside {repository}: {asset_url}")
        if not parsed.path.rsplit("/", 1)[-1] or parsed.query or parsed.fragment:
            raise PruneError(f"malformed asset URL: {asset_url}")
        if asset_url in referenced:
            raise PruneError(f"duplicate asset URL in {path}: {asset_url}")
        referenced.add(asset_url)
    return referenced


def preflight_referenced_assets(referenced: set[str], available: set[str]) -> None:
    missing = sorted(referenced - available)
    if missing:
        raise PruneError(f"catalog references {len(missing)} missing Release asset(s): {missing[:3]}")


def prune(args: argparse.Namespace) -> None:
    referenced = catalog_asset_urls(Path(args.catalog), args.repository)
    referenced |= catalog_asset_urls(Path(args.retained_catalog), args.repository)
    releases_result = subprocess.run(
        [
            "gh", "api", "--paginate", "--jq",
            ".[] | select(.tag_name | startswith(\"dnf5-aarch64-\")) "
            "| [.id, .tag_name, .created_at] | @tsv",
            f"repos/{args.repository}/releases?per_page=100",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if releases_result.returncode:
        raise PruneError("cannot enumerate RPM releases: " + releases_result.stderr.strip())
    releases: dict[str, dict[str, str]] = {}
    for line in releases_result.stdout.splitlines():
        fields = line.split("\t", 2)
        if len(fields) == 3:
            releases[fields[0]] = {"tag": fields[1], "created_at": fields[2]}

    result = subprocess.run(
        [
            "gh", "api", "--paginate", "--jq",
            ".[] | select(.tag_name | startswith(\"dnf5-aarch64-\")) "
            "| . as $release | .assets[] "
            "| [$release.id, .id, .browser_download_url, .created_at] | @tsv",
            f"repos/{args.repository}/releases?per_page=100",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise PruneError("cannot enumerate RPM package release assets: " + result.stderr.strip())
    available = set()
    parsed_assets = []
    for line in result.stdout.splitlines():
        fields = line.split("\t", 3)
        if len(fields) == 4:
            parsed_assets.append(fields)
            available.add(fields[2])
    preflight_referenced_assets(referenced, available)
    cutoff = datetime.now(timezone.utc) - timedelta(days=args.retain_days)
    removed = 0
    kept_recent = 0
    releases_to_keep: set[str] = set()
    for fields in parsed_assets:
        release_id, asset_id, url, created_at = fields
        if url in referenced:
            releases_to_keep.add(release_id)
            continue
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if created >= cutoff:
            releases_to_keep.add(release_id)
            kept_recent += 1
            continue
        deleted = subprocess.run(
            [
                "gh", "api", "--method", "DELETE",
                f"repos/{args.repository}/releases/assets/{asset_id}",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if deleted.returncode:
            raise PruneError(
                f"failed to delete stale release asset {asset_id}: {deleted.stderr.strip()}"
            )
        removed += 1
    deleted_releases = 0
    for release_id, release in releases.items():
        if release_id in releases_to_keep:
            continue
        created = datetime.fromisoformat(release["created_at"].replace("Z", "+00:00"))
        if created >= cutoff:
            continue
        deleted_release = subprocess.run(
            [
                "gh", "api", "--method", "DELETE",
                f"repos/{args.repository}/releases/{release_id}",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if deleted_release.returncode:
            raise PruneError(
                f"failed to delete empty release {release['tag']}: {deleted_release.stderr.strip()}"
            )
        deleted_tag = subprocess.run(
            [
                "gh", "api", "--method", "DELETE",
                f"repos/{args.repository}/git/refs/tags/{release['tag']}",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if deleted_tag.returncode:
            raise PruneError(
                f"failed to delete tag {release['tag']}: {deleted_tag.stderr.strip()}"
            )
        deleted_releases += 1
    print(
        f"Removed {removed} stale asset(s) and {deleted_releases} empty release(s); "
        f"retained {kept_recent} recent asset(s)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--retained-catalog", required=True,
                        help="second catalog whose assets must remain reachable")
    parser.add_argument("--retain-days", type=int, default=14)
    args = parser.parse_args()
    try:
        prune(args)
    except (OSError, json.JSONDecodeError, PruneError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
