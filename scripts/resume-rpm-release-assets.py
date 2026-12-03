#!/usr/bin/env python3
"""Reuse matching RPM assets from previous or partially completed sync runs."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


class ResumeError(RuntimeError):
    pass


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def asset_filename(package: dict[str, str], revision: str) -> str:
    name_hash = hashlib.sha256(package["Package"].encode()).hexdigest()[:10]
    return f"pkg-{name_hash}-{package['SHA256'][:20]}-{revision[:12]}.rpm"


def list_assets(repository: str) -> list[dict[str, str]]:
    result = subprocess.run(
        [
            "gh",
            "api",
            "--paginate",
            "--jq",
            ".[] | select(.tag_name | startswith(\"dnf5-aarch64-\")) "
            "| .assets[] | [.name, .browser_download_url, (.digest // \"\")] | @tsv",
            f"repos/{repository}/releases?per_page=100",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise ResumeError("cannot enumerate existing RPM assets: " + result.stderr.strip())
    assets = []
    for line in result.stdout.splitlines():
        fields = line.split("\t", 2)
        if len(fields) == 3:
            assets.append({"name": fields[0], "url": fields[1], "digest": fields[2]})
    return assets


def make_plan(
    selection: list[dict[str, str]],
    assets: list[dict[str, str]],
    repository: str,
    revision: str,
) -> tuple[list[dict[str, str]], dict[str, dict[str, str]]]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ResumeError("repository must be in OWNER/REPO form")
    if not re.fullmatch(r"[0-9a-f]{12,}", revision):
        raise ResumeError("converter revision must be a hexadecimal revision")

    expected: dict[str, dict[str, str]] = {}
    for package in selection:
        name = package.get("Package", "")
        source_hash = package.get("SHA256", "")
        if not name or not SHA256_RE.fullmatch(source_hash):
            raise ResumeError("selection contains a package without a valid name and SHA256")
        if name in expected:
            raise ResumeError(f"selection contains duplicate package {name}")
        expected[name] = package

    expected_by_filename = {
        asset_filename(package, revision): name for name, package in expected.items()
    }
    if len(expected_by_filename) != len(expected):
        raise ResumeError("selection contains packages with colliding Release asset names")
    base_url = f"https://github.com/{repository}/releases/download/"
    reusable: dict[str, dict[str, str]] = {}
    # GitHub returns releases newest first; the first exact match wins if a retry
    # ever left the same deterministic filename in more than one release.
    for asset in assets:
        filename = asset.get("name", "")
        name = expected_by_filename.get(filename)
        if name is None or name in reusable:
            continue
        digest = asset.get("digest", "")
        url = asset.get("url", "")
        if not digest.startswith("sha256:") or not SHA256_RE.fullmatch(digest[7:]):
            continue
        if not url.startswith(base_url) or url.rsplit("/", 1)[-1] != filename:
            continue
        reusable[name] = {
            "asset_url": url,
            "rpm_sha256": digest[7:],
            "rpm_filename": filename,
        }

    missing = [package for package in selection if package["Package"] not in reusable]
    return missing, reusable


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    partial.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    partial.replace(path)


def run(args: argparse.Namespace) -> None:
    try:
        selection = json.loads(Path(args.selection).read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ResumeError(f"cannot read package selection: {error}") from error
    if not isinstance(selection, list):
        raise ResumeError("package selection is not a list")

    missing, reusable = make_plan(
        selection, list_assets(args.repository), args.repository, args.revision
    )
    checksums = {
        asset["rpm_sha256"]: asset["asset_url"] for asset in reusable.values()
    }
    write_json(Path(args.missing_selection), missing)
    write_json(
        Path(args.asset_urls),
        {"by_package": reusable, "by_checksum": checksums},
    )
    print(
        f"Release checkpoint: reusing {len(reusable)} RPM assets; "
        f"{len(missing)} package(s) still need conversion and upload"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--selection", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--missing-selection", required=True)
    parser.add_argument("--asset-urls", required=True)
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, json.JSONDecodeError, ResumeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
