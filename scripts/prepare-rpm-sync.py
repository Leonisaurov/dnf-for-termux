#!/usr/bin/env python3
"""Prepare an incremental Termux APT to RPM repository synchronization."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


class SyncError(RuntimeError):
    pass


def read_json(path: Path, *, optional: bool = False):
    if optional and not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise SyncError(f"cannot read JSON file {path}: {error}") from error


def package_name(rpm: Path) -> str:
    result = subprocess.run(
        ["rpm", "-qp", "--qf", "%{NAME}", str(rpm)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise SyncError(f"cannot read package name from {rpm}: {result.stderr.strip()}")
    return result.stdout.strip()


def rpm_identity(rpm: Path) -> dict[str, str]:
    result = subprocess.run(
        ["rpm", "-qp", "--qf", "%{NAME}|%{EPOCH}|%{VERSION}-%{RELEASE}", str(rpm)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise SyncError(f"cannot read package identity from {rpm}: {result.stderr.strip()}")
    name, epoch, version = result.stdout.strip().split("|", 2)
    return {"name": name, "epoch": "0" if epoch == "(none)" else epoch, "version": version}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare(args: argparse.Namespace) -> None:
    selection_path = Path(args.selection)
    old_path = Path(args.previous_catalog)
    work = Path(args.work)
    try:
        selected = json.loads(selection_path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise SyncError(f"cannot read resolved APT selection: {error}") from error
    if not isinstance(selected, list):
        raise SyncError("resolved APT selection is not a package list")

    previous = read_json(old_path, optional=True) or {}
    previous_packages = previous.get("packages", {})
    same_converter = previous.get("converter_revision") == args.revision
    project_rpms = sorted(Path(args.project_rpms).glob("*.rpm"))
    project_packages = {rpm_identity(rpm)["name"]: rpm for rpm in project_rpms}
    if len(project_packages) != len(project_rpms):
        raise SyncError("project RPM directory contains duplicate package names")
    changed: list[dict[str, str]] = []
    current: dict[str, dict[str, str]] = {}
    replaced_apt_packages: dict[str, dict[str, str]] = {}
    for package in selected:
        name = package.get("Package", "")
        source_hash = package.get("SHA256", "")
        if not name or len(source_hash) != 64:
            raise SyncError("resolved APT selection contains a package without a valid SHA256")
        if name in project_packages:
            replacement = rpm_identity(project_packages[name])
            replaced_apt_packages[name] = {
                "source_sha256": source_hash,
                "version": package["Version"],
                "replacement_evr": f"{replacement['epoch']}:{replacement['version']}",
            }
            continue
        old_package = previous_packages.get(name, {})
        reusable = (
            same_converter
            and old_package.get("source_sha256") == source_hash
            and old_package.get("asset_url", "").startswith("https://github.com/")
            and len(old_package.get("rpm_sha256", "")) == 64
        )
        if not reusable:
            changed.append(package)
        current[name] = {
            "source_sha256": source_hash,
            "version": package["Version"],
            "architecture": package["Architecture"],
            "asset_url": old_package.get("asset_url", "") if reusable else "",
            "rpm_sha256": old_package.get("rpm_sha256", "") if reusable else "",
            "rpm_filename": old_package.get("rpm_filename", "") if reusable else "",
        }

    work.mkdir(parents=True, exist_ok=True)
    (work / "changed-selection.json").write_text(json.dumps(changed, indent=2) + "\n")
    (work / "current-catalog.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "converter_revision": args.revision,
                "packages": current,
                "replaced_apt_packages": replaced_apt_packages,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    (work / "changed-packages.txt").write_text(
        "".join(f"{package['Package']}\n" for package in changed)
    )
    print(
        f"Incremental sync: {len(changed)} packages to convert; "
        f"{len(current) - len(changed)} unchanged packages reuse published RPMs; "
        f"{len(replaced_apt_packages)} APT package name(s) use the project stack build"
    )


def finish(args: argparse.Namespace) -> None:
    current_path = Path(args.current_catalog)
    assets_path = Path(args.asset_urls)
    catalog_path = Path(args.output)
    catalog = read_json(current_path)
    assets = read_json(assets_path)
    by_package = assets.get("by_package", {})
    for name, package in catalog.get("packages", {}).items():
        if not package.get("asset_url"):
            uploaded = by_package.get(name)
            if not uploaded:
                raise SyncError(f"new or updated package {name} has no uploaded Release asset")
            package.update(uploaded)
        if len(package.get("rpm_sha256", "")) != 64 or not package.get("asset_url"):
            raise SyncError(f"package {name} has incomplete published asset metadata")

    project_packages: dict[str, dict[str, str]] = {}
    for rpm in sorted(Path(args.project_rpms).glob("*.rpm")):
        name = package_name(rpm)
        if name in project_packages:
            raise SyncError(f"duplicate project package in published repo: {name}")
        project_packages[name] = {"rpm_sha256": sha256(rpm), "rpm_filename": rpm.name}
    if not project_packages:
        raise SyncError("project RPM set is empty")
    catalog["project_packages"] = project_packages
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n")
    print(
        f"Catalog prepared: {len(catalog['packages'])} official packages and "
        f"{len(project_packages)} project packages"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("--selection", required=True)
    prepare_parser.add_argument("--previous-catalog", required=True)
    prepare_parser.add_argument("--revision", required=True)
    prepare_parser.add_argument("--project-rpms", required=True)
    prepare_parser.add_argument("--work", required=True)
    finish_parser = commands.add_parser("finish")
    finish_parser.add_argument("--current-catalog", required=True)
    finish_parser.add_argument("--asset-urls", required=True)
    finish_parser.add_argument("--project-rpms", required=True)
    finish_parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        (prepare if args.command == "prepare" else finish)(args)
    except (SyncError, OSError, KeyError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
