#!/usr/bin/env python3
"""Merge changed RPM metadata with the signed repository's prior catalog."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time
import xml.etree.ElementTree as ET


NAMESPACES = {
    "primary": "http://linux.duke.edu/metadata/common",
    "filelists": "http://linux.duke.edu/metadata/filelists",
    "other": "http://linux.duke.edu/metadata/other",
    "repo": "http://linux.duke.edu/metadata/repo",
    "rpm": "http://linux.duke.edu/metadata/rpm",
}


class MergeError(RuntimeError):
    pass


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def child(node: ET.Element, name: str) -> ET.Element | None:
    return next((item for item in node if localname(item.tag) == name), None)


def read_metadata(repomd: Path, data_dir: Path, kind: str) -> bytes:
    root = ET.fromstring(repomd.read_bytes())
    for data in root:
        if localname(data.tag) != "data" or data.get("type") != kind:
            continue
        location = child(data, "location")
        if location is None or not location.get("href"):
            break
        path = data_dir / location.get("href", "")
        compressed = path.read_bytes()
        checksum = child(data, "checksum")
        if checksum is None or not checksum.text:
            raise MergeError(f"{kind} metadata has no checksum in {repomd}")
        if hashlib.sha256(compressed).hexdigest() != checksum.text.strip():
            raise MergeError(f"{kind} metadata checksum mismatch in {repomd}")
        try:
            opened = gzip.decompress(compressed)
        except OSError as error:
            raise MergeError(f"{kind} metadata is not valid gzip: {path}") from error
        open_checksum = child(data, "open-checksum")
        if open_checksum is not None and open_checksum.text:
            if hashlib.sha256(opened).hexdigest() != open_checksum.text.strip():
                raise MergeError(f"{kind} metadata open checksum mismatch in {repomd}")
        return opened
    raise MergeError(f"{repomd} has no {kind} metadata")


def package_id(kind: str, package: ET.Element) -> str:
    if kind == "primary":
        checksum = next(
            (node for node in package.iter() if localname(node.tag) == "checksum"), None
        )
        return checksum.text.strip() if checksum is not None and checksum.text else ""
    return package.get("pkgid", "")


def package_name(kind: str, package: ET.Element) -> str:
    if kind != "primary":
        return package.get("name", "")
    name = child(package, "name")
    return name.text.strip() if name is not None and name.text else ""


def metadata_entries(data: bytes, kind: str) -> tuple[ET.Element, list[ET.Element]]:
    root = ET.fromstring(data)
    entries = [node for node in root if localname(node.tag) == "package"]
    return root, entries


def remove_checksums(previous: dict, current: dict) -> set[str]:
    if not previous:
        return set()
    old_packages = previous.get("packages", {})
    new_packages = current.get("packages", {})
    revision_changed = previous.get("converter_revision") != current.get("converter_revision")
    removed: set[str] = set()
    for name, old in old_packages.items():
        new = new_packages.get(name)
        if revision_changed or new is None or new.get("source_sha256") != old.get("source_sha256"):
            checksum = old.get("rpm_sha256", "")
            if checksum:
                removed.add(checksum)
    for old in previous.get("project_packages", {}).values():
        checksum = old.get("rpm_sha256", "")
        if checksum:
            removed.add(checksum)
    return removed


def write_merged(args: argparse.Namespace) -> None:
    current = json.loads(Path(args.current_catalog).read_text())
    previous_path = Path(args.previous_catalog)
    previous = json.loads(previous_path.read_text()) if previous_path.is_file() else {}
    has_previous = bool(previous.get("converter_revision")) and Path(args.previous_repomd).is_file()
    removed = remove_checksums(previous, current) if has_previous else set()

    old_repomd = Path(args.previous_repomd)
    old_dir = old_repomd.parent.parent if old_repomd.parent.name == "repodata" else old_repomd.parent
    new_repomd = Path(args.new_repomd)
    new_dir = new_repomd.parent.parent if new_repomd.parent.name == "repodata" else new_repomd.parent
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    repo_data: list[tuple[str, str, str, int, str, int]] = []

    for kind in ("primary", "filelists", "other"):
        current_data = read_metadata(new_repomd, new_dir, kind)
        new_root, new_entries = metadata_entries(current_data, kind)
        merged: dict[str, ET.Element] = {}
        if has_previous:
            old_data = read_metadata(old_repomd, old_dir, kind)
            _, old_entries = metadata_entries(old_data, kind)
            for entry in old_entries:
                checksum = package_id(kind, entry)
                if checksum and checksum not in removed:
                    merged[checksum] = entry
        for entry in new_entries:
            checksum = package_id(kind, entry)
            if not checksum:
                raise MergeError(f"new {kind} metadata contains a package without pkgid")
            merged[checksum] = entry

        expected = {
            value.get("rpm_sha256", "")
            for value in list(current.get("packages", {}).values())
            + list(current.get("project_packages", {}).values())
        }
        present = {package_id(kind, entry) for entry in merged.values()}
        missing = sorted(value for value in expected - present if value)
        if missing:
            raise MergeError(f"merged {kind} metadata is missing {len(missing)} current RPM(s)")
        if kind == "primary":
            current_names = set(current.get("packages", {})) | set(
                current.get("project_packages", {})
            )
            actual_names = {package_name(kind, entry) for entry in merged.values()}
            missing_names = sorted(current_names - actual_names)
            if missing_names:
                raise MergeError(
                    "merged primary metadata lacks package names: " + ", ".join(missing_names[:20])
                )
            by_checksum = {package_id(kind, entry): entry for entry in merged.values()}
            for name, package in current.get("packages", {}).items():
                entry = by_checksum.get(package.get("rpm_sha256", ""))
                location = child(entry, "location") if entry is not None else None
                if location is None or location.get("href") != package.get("asset_url"):
                    raise MergeError(f"primary metadata has an incorrect Release URL for {name}")
            for name, package in current.get("project_packages", {}).items():
                entry = by_checksum.get(package.get("rpm_sha256", ""))
                location = child(entry, "location") if entry is not None else None
                if location is None or location.get("href") != package.get("rpm_filename"):
                    raise MergeError(f"primary metadata has an incorrect Pages URL for {name}")

        new_root[:] = sorted(
            merged.values(),
            key=lambda entry: (package_name(kind, entry), package_id(kind, entry)),
        )
        new_root.set("packages", str(len(merged)))
        ET.register_namespace("", NAMESPACES[kind])
        ET.register_namespace("rpm", NAMESPACES["rpm"])
        opened = ET.tostring(new_root, encoding="utf-8", xml_declaration=True)
        compressed = gzip.compress(opened, compresslevel=9, mtime=0)
        compressed_hash = hashlib.sha256(compressed).hexdigest()
        opened_hash = hashlib.sha256(opened).hexdigest()
        filename = f"{compressed_hash}-{kind}.xml.gz"
        (output / filename).write_bytes(compressed)
        repo_data.append(
            (
                kind,
                compressed_hash,
                opened_hash,
                len(compressed),
                f"repodata/{filename}",
                len(opened),
            )
        )
        print(f"{kind}: {len(merged)} package records")

    ET.register_namespace("", NAMESPACES["repo"])
    root = ET.Element(f"{{{NAMESPACES['repo']}}}repomd")
    ET.SubElement(root, f"{{{NAMESPACES['repo']}}}revision").text = str(now)
    for kind, checksum, open_checksum, size, href, open_size in repo_data:
        data = ET.SubElement(root, f"{{{NAMESPACES['repo']}}}data", {"type": kind})
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}checksum", {"type": "sha256"}).text = checksum
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}open-checksum", {"type": "sha256"}).text = open_checksum
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}location", {"href": href})
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}timestamp").text = str(now)
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}size").text = str(size)
        ET.SubElement(data, f"{{{NAMESPACES['repo']}}}open-size").text = str(open_size)
    (output / "repomd.xml").write_bytes(
        ET.tostring(root, encoding="utf-8", xml_declaration=True)
    )
    print(
        f"Merged {len(current.get('packages', {}))} official packages and "
        f"{len(current.get('project_packages', {}))} project packages"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-repomd", required=True)
    parser.add_argument("--previous-catalog", required=True)
    parser.add_argument("--current-catalog", required=True)
    parser.add_argument("--new-repomd", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        write_merged(args)
    except (OSError, KeyError, json.JSONDecodeError, ET.ParseError, MergeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
