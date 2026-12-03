#!/usr/bin/env python3
"""Fetch Release RPMs needed to generate metadata absent from the prior repo."""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


class FetchAssetsError(RuntimeError):
    pass


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def previous_primary_checksums(repomd_path: Path) -> set[str]:
    if not repomd_path.is_file():
        return set()
    try:
        root = ET.fromstring(repomd_path.read_bytes())
    except (OSError, ET.ParseError) as error:
        raise FetchAssetsError(f"cannot read previous repomd.xml: {error}") from error
    repository_root = repomd_path.parent.parent if repomd_path.parent.name == "repodata" else repomd_path.parent
    for data in root:
        if localname(data.tag) != "data" or data.get("type") != "primary":
            continue
        location = next((node for node in data if localname(node.tag) == "location"), None)
        checksum = next((node for node in data if localname(node.tag) == "checksum"), None)
        open_checksum = next(
            (node for node in data if localname(node.tag) == "open-checksum"), None
        )
        href = location.get("href", "") if location is not None else ""
        relative = Path(href)
        if not href or relative.is_absolute() or ".." in relative.parts:
            raise FetchAssetsError("previous primary metadata has an unsafe location")
        if checksum is None or not checksum.text:
            raise FetchAssetsError("previous primary metadata has no checksum")
        compressed = (repository_root / relative).read_bytes()
        if hashlib.sha256(compressed).hexdigest() != checksum.text.strip():
            raise FetchAssetsError("previous primary metadata checksum mismatch")
        try:
            opened = gzip.decompress(compressed)
            metadata = ET.fromstring(opened)
        except (OSError, ET.ParseError) as error:
            raise FetchAssetsError("previous primary metadata is invalid") from error
        if open_checksum is not None and open_checksum.text:
            if hashlib.sha256(opened).hexdigest() != open_checksum.text.strip():
                raise FetchAssetsError("previous primary metadata open checksum mismatch")
        checksums = set()
        for package in metadata:
            if localname(package.tag) != "package":
                continue
            checksum_node = next(
                (node for node in package.iter() if localname(node.tag) == "checksum"), None
            )
            if checksum_node is not None and checksum_node.text:
                checksums.add(checksum_node.text.strip())
        return checksums
    raise FetchAssetsError("previous repomd.xml has no primary metadata")


def preserved_checksums(current: dict, previous: dict, metadata_checksums: set[str]) -> set[str]:
    if current.get("converter_revision") != previous.get("converter_revision"):
        return set()
    previous_packages = previous.get("packages", {})
    preserved = set()
    for name, package in current.get("packages", {}).items():
        old = previous_packages.get(name, {})
        checksum = package.get("rpm_sha256", "")
        if (
            checksum
            and old.get("source_sha256") == package.get("source_sha256")
            and old.get("rpm_sha256") == checksum
            and checksum in metadata_checksums
        ):
            preserved.add(checksum)
    return preserved


def fetch_one(package: dict[str, str], target: Path, repository: str) -> str:
    filename = package.get("rpm_filename", "")
    checksum = package.get("rpm_sha256", "")
    url = package.get("asset_url", "")
    base_url = f"https://github.com/{repository}/releases/download/"
    if (
        not filename
        or Path(filename).name != filename
        or not filename.endswith(".rpm")
        or not SHA256_RE.fullmatch(checksum)
        or not url.startswith(base_url)
        or url.rsplit("/", 1)[-1] != filename
    ):
        raise FetchAssetsError(f"invalid Release asset metadata for {filename or '(unnamed package)'}")

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and sha256(target) == checksum:
        return "local"
    target.unlink(missing_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    result = subprocess.run(
        [
            "curl",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--retry",
            "3",
            "--retry-delay",
            "2",
            "--connect-timeout",
            "30",
            "--max-time",
            "900",
            "--output",
            str(partial),
            url,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        partial.unlink(missing_ok=True)
        raise FetchAssetsError(
            f"download failed for {filename} ({result.returncode}): {result.stderr.strip()}"
        )
    if not partial.is_file() or sha256(partial) != checksum:
        partial.unlink(missing_ok=True)
        raise FetchAssetsError(f"downloaded RPM SHA256 mismatch for {filename}")
    partial.replace(target)
    return "downloaded"


def fetch(args: argparse.Namespace) -> None:
    try:
        current = json.loads(Path(args.current_catalog).read_text())
        previous = json.loads(Path(args.previous_catalog).read_text()) if Path(args.previous_catalog).is_file() else {}
    except (OSError, json.JSONDecodeError) as error:
        raise FetchAssetsError(f"cannot read repository catalog: {error}") from error
    packages = current.get("packages", {}) if isinstance(current, dict) else None
    if not isinstance(packages, dict) or not all(
        isinstance(name, str) and isinstance(package, dict)
        for name, package in packages.items()
    ):
        raise FetchAssetsError("current catalog has no package map")
    if not isinstance(previous, dict):
        raise FetchAssetsError("previous catalog is not an object")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository):
        raise FetchAssetsError("repository must be in OWNER/REPO form")
    if not 1 <= args.jobs <= 32:
        raise FetchAssetsError("jobs must be between 1 and 32")

    metadata_checksums = previous_primary_checksums(Path(args.previous_repomd))
    already_in_repo = preserved_checksums(current, previous, metadata_checksums)
    needed = [
        (name, package)
        for name, package in packages.items()
        if package.get("rpm_sha256") not in already_in_repo
    ]
    prior_count = len(packages) - len(needed)
    filenames = [package.get("rpm_filename", "") for _, package in needed]
    if len(set(filenames)) != len(filenames):
        raise FetchAssetsError("current catalog contains duplicate RPM filenames")

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    local_count = 0
    downloaded_count = 0
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {
            executor.submit(
                fetch_one,
                package,
                output / package.get("rpm_filename", ""),
                args.repository,
            ): name
            for name, package in needed
        }
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                if future.result() == "local":
                    local_count += 1
                else:
                    downloaded_count += 1
            except Exception as error:
                failures.append(f"{name}: {error}")
    if failures:
        failures.sort()
        raise FetchAssetsError("failed to fetch Release RPMs:\n" + "\n".join(failures))
    print(
        f"RPM metadata inputs: {prior_count} package(s) already in prior repodata, "
        f"{local_count} verified in workspace, {downloaded_count} downloaded"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--current-catalog", required=True)
    parser.add_argument("--previous-catalog", required=True)
    parser.add_argument("--previous-repomd", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    try:
        fetch(args)
    except (OSError, FetchAssetsError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
