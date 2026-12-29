#!/usr/bin/env python3
"""Verify one Termux .deb against an already GPG-verified InRelease index."""

from __future__ import annotations

import argparse
import gzip
import hashlib
from pathlib import Path
import re
import sys


class PackageIndexError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def signed_sha256_entry(inrelease: Path, relative_path: str) -> tuple[str, int]:
    lines = inrelease.read_text(encoding="utf-8").splitlines()
    active = False
    for line in lines:
        if line == "SHA256:":
            active = True
            continue
        if active and re.fullmatch(r"[A-Z][A-Za-z0-9-]*:", line):
            break
        if active:
            fields = line.split()
            if len(fields) == 3 and fields[2] == relative_path:
                return fields[0], int(fields[1])
    raise PackageIndexError(f"signed InRelease has no SHA256 entry for {relative_path}")


def package_stanza(packages_gz: Path, package: str, version: str, arch: str) -> dict[str, str]:
    text = gzip.decompress(packages_gz.read_bytes()).decode("utf-8")
    for stanza in text.split("\n\n"):
        fields: dict[str, str] = {}
        for line in stanza.splitlines():
            if line and not line[0].isspace() and ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value
        if (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) == (
            package, version, arch
        ):
            return fields
    raise PackageIndexError(f"signed Packages index has no {package}={version} for {arch}")


def verify(args: argparse.Namespace) -> None:
    repo_index_path = f"main/binary-{args.arch}/Packages.gz"
    expected_index_sha, expected_index_size = signed_sha256_entry(args.inrelease, repo_index_path)
    if args.packages_gz.stat().st_size != expected_index_size:
        raise PackageIndexError("Packages.gz size does not match signed InRelease")
    if sha256(args.packages_gz) != expected_index_sha:
        raise PackageIndexError("Packages.gz SHA256 does not match signed InRelease")

    fields = package_stanza(args.packages_gz, args.package, args.version, args.arch)
    if fields.get("Filename") != args.filename:
        raise PackageIndexError(
            f"signed index filename mismatch: {fields.get('Filename')!r} != {args.filename!r}"
        )
    indexed_sha = fields.get("SHA256", "")
    if indexed_sha != args.expected_sha256:
        raise PackageIndexError(
            f"signed package SHA256 changed: {indexed_sha or 'missing'} != {args.expected_sha256}"
        )
    if sha256(args.deb) != indexed_sha:
        raise PackageIndexError("downloaded .deb SHA256 does not match signed Packages index")
    print(
        f"Verified {args.package} {args.version} {args.arch} via signed InRelease; "
        f"SHA256={indexed_sha}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inrelease", type=Path, required=True)
    parser.add_argument("--packages-gz", type=Path, required=True)
    parser.add_argument("--deb", type=Path, required=True)
    parser.add_argument("--package", default="fmt")
    parser.add_argument("--version", default="1:12.2.1")
    parser.add_argument("--arch", default="aarch64")
    parser.add_argument("--filename", default="pool/main/f/fmt/fmt_1:12.2.1_aarch64.deb")
    parser.add_argument("--expected-sha256", default="562111c110ef5b8ebdfd0688c8d63c890aa255e0091567d2fabbe86f49a0b537")
    args = parser.parse_args()
    try:
        verify(args)
    except (OSError, PackageIndexError, gzip.BadGzipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
