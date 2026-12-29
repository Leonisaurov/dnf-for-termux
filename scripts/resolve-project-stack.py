#!/usr/bin/env python3
"""Fetch the exact project-stack RPM versions described by package recipes."""

from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from rpm_repo_paths import local_metadata_path, resolve_repo_url


STACK = (
    "dnf5", "rpm", "libpopt", "libsolv", "librepo", "libcomps",
    "zchunk", "createrepo-c", "dnf-hello",
)
NAMESPACES = {"repo": "http://linux.duke.edu/metadata/repo", "common": "http://linux.duke.edu/metadata/common"}
ASSIGNMENT = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*?)\s*$")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class StackError(RuntimeError):
    pass


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def package_recipe(path: Path) -> tuple[str, str]:
    variables: dict[str, str] = {}
    for raw_line in path.read_text().splitlines():
        match = ASSIGNMENT.match(raw_line)
        if not match:
            continue
        name, value = match.groups()
        value = value.strip()
        if value.startswith(("\"", "'")) and value.endswith(value[0]):
            value = value[1:-1]
        value = value.split(" #", 1)[0].strip()
        value = VARIABLE.sub(lambda found: variables.get(found.group(1) or found.group(2), found.group(0)), value)
        variables[name] = value
    version = variables.get("TERMUX_PKG_VERSION", "")
    revision = variables.get("TERMUX_PKG_REVISION", "0")
    if not version or not revision:
        raise StackError(f"cannot read version and revision from {path}")
    return version, revision


def download(url: str, target: Path) -> None:
    result = subprocess.run(
        ["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3", "--output", str(target), url],
        check=False,
    )
    if result.returncode:
        raise StackError(f"failed to download project RPM: {url}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_project_href(
    root: ET.Element,
    name: str,
    arch: str,
    expected_sha: str,
    version: str,
    release: str,
    use_published_catalog: bool,
) -> str:
    matches: list[str] = []
    stale_nevras: list[str] = []
    for package in root:
        if localname(package.tag) != "package":
            continue
        package_name = next(
            (item.text or "" for item in package if localname(item.tag) == "name"), ""
        )
        if package_name != name:
            continue
        package_arch = next(
            (item.text or "" for item in package if localname(item.tag) == "arch"), ""
        )
        rpm_version = next(
            (item for item in package if localname(item.tag) == "version"), None
        )
        location = next(
            (item for item in package if localname(item.tag) == "location"), None
        )
        checksum_node = next(
            (item for item in package if localname(item.tag) == "checksum"), None
        )
        checksum = checksum_node.text.strip() if checksum_node is not None and checksum_node.text else ""
        checksum_is_sha256 = checksum_node is not None and checksum_node.get("type") == "sha256"
        recipe_nevra_matches = (
            not version
            or (rpm_version is not None
                and rpm_version.get("ver") == version
                and rpm_version.get("rel") == release)
        )
        identity_matches = (
            checksum_is_sha256 and checksum == expected_sha
            if use_published_catalog
            else rpm_version is not None
            and rpm_version.get("ver") == version
            and rpm_version.get("rel") == release
        )
        if use_published_catalog and checksum_is_sha256 and checksum == expected_sha and not recipe_nevra_matches:
            if rpm_version is not None:
                stale_nevras.append(
                    f"{rpm_version.get('ver', '?')}-{rpm_version.get('rel', '?')}"
                )
        if (
            rpm_version is not None
            and package_arch == arch
            and identity_matches
            and recipe_nevra_matches
            and location is not None
            and location.get("href")
        ):
            matches.append(location.get("href", ""))
    if len(matches) != 1:
        expected = f"SHA256 {expected_sha}" if use_published_catalog else f"{version}-{release}"
        if stale_nevras:
            raise StackError(
                f"published {name} RPM NEVRA {', '.join(stale_nevras)} differs from recipe {version}-{release}"
            )
        raise StackError(
            f"expected one {name} project RPM ({expected}) in the current repo, found {len(matches)}"
        )
    return matches[0]


def resolve(args: argparse.Namespace) -> None:
    base = args.baseurl.rstrip("/") + "/"
    repodata_dir = Path(args.repodata_dir)
    repomd_path = repodata_dir / "repodata" / "repomd.xml"
    repomd_bytes = repomd_path.read_bytes()
    repomd = ET.fromstring(repomd_bytes)
    primary_href = ""
    for data in repomd:
        if localname(data.tag) != "data" or data.get("type") != "primary":
            continue
        location = next((item for item in data if localname(item.tag) == "location"), None)
        if location is not None:
            primary_href = location.get("href", "")
            break
    if not primary_href:
        raise StackError("published RPM repository has no primary metadata")
    try:
        primary_path = local_metadata_path(repodata_dir, primary_href)
    except ValueError as error:
        raise StackError(str(error)) from error
    primary_bytes = primary_path.read_bytes()
    if primary_href.endswith(".gz"):
        primary_bytes = gzip.decompress(primary_bytes)
    elif primary_href.endswith(".bz2"):
        primary_bytes = bz2.decompress(primary_bytes)
    elif primary_href.endswith(".xz"):
        primary_bytes = lzma.decompress(primary_bytes)
    root = ET.fromstring(primary_bytes)

    catalog_path = Path(args.catalog) if args.catalog else None
    catalog = json.loads(catalog_path.read_text()) if catalog_path and catalog_path.is_file() else {}
    published_projects = catalog.get("project_packages", {})
    stack = tuple(args.stack)
    if not isinstance(published_projects, dict):
        raise StackError("published project catalog has an invalid project_packages mapping")
    catalog_complete = all(name in published_projects for name in stack)
    if args.require_complete_catalog and not catalog_complete:
        missing = sorted(set(stack) - set(published_projects))
        raise StackError(f"published project catalog lacks stack packages: {missing}")
    use_published_catalog = bool(args.require_complete_catalog or catalog_complete)

    recipes = Path(args.recipes)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    count = 0
    for name in stack:
        version, release = package_recipe(recipes / name / "build.sh")
        expected_sha = ""
        if use_published_catalog:
            project_entry = published_projects[name]
            expected_sha = project_entry.get("rpm_sha256", "") if isinstance(project_entry, dict) else ""
            if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
                raise StackError(f"published project catalog has no valid RPM SHA256 for {name}")
        else:
            version, release = package_recipe(recipes / name / "build.sh")
        href = select_project_href(
            root, name, args.arch, expected_sha, version, release, use_published_catalog
        )
        url = resolve_repo_url(base, href)
        target = output / Path(urllib.parse.urlparse(href).path).name
        download(url, target)
        if expected_sha and sha256(target) != expected_sha:
            target.unlink(missing_ok=True)
            raise StackError(f"downloaded project RPM has the wrong SHA256: {name}")
        count += 1
    source = "the verified published catalog" if use_published_catalog else "exact recipe versions"
    print(f"Fetched {count} project RPMs using {source}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseurl", required=True)
    parser.add_argument("--repodata-dir", required=True)
    parser.add_argument("--catalog")
    parser.add_argument("--recipes", default="packages")
    parser.add_argument("--output", required=True)
    parser.add_argument("--arch", default="aarch64")
    parser.add_argument("--stack", nargs="+", default=STACK)
    parser.add_argument("--require-complete-catalog", action="store_true")
    args = parser.parse_args()
    try:
        resolve(args)
    except (OSError, ET.ParseError, StackError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
