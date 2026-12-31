#!/usr/bin/env python3
"""Reject DEB payload paths already present in an RPM-managed root."""

from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile


def deb_paths(deb: Path) -> set[str]:
    process = subprocess.Popen(
        ["dpkg-deb", "--fsys-tarfile", str(deb)], stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None
    paths: set[str] = set()
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                raw = member.name
                while raw.startswith("./"):
                    raw = raw[2:]
                relative = PurePosixPath(raw)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError(f"unsafe DEB payload path: {raw}")
                normalized = PurePosixPath("/") / relative
                paths.add(str(normalized))
    finally:
        process.stdout.close()
    stderr = process.stderr.read().decode(errors="replace") if process.stderr else ""
    if process.stderr:
        process.stderr.close()
    status = process.wait()
    if status:
        raise ValueError(f"dpkg-deb could not read {deb}: {stderr.strip()}")
    return paths


def check(deb: Path, rpm_file_list: Path) -> list[str]:
    rpm_paths = {
        str(PurePosixPath(line.strip())) for line in rpm_file_list.read_text().splitlines()
        if line.strip().startswith("/")
    }
    return sorted(deb_paths(deb) & rpm_paths)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deb", type=Path, required=True)
    parser.add_argument("--rpm-files", type=Path, required=True,
                        help="absolute paths from `rpm -qal` in the target root")
    args = parser.parse_args()
    try:
        collisions = check(args.deb, args.rpm_files)
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f"FAIL: cross-manager file preflight could not validate input: {error}", file=sys.stderr)
        return 2
    if collisions:
        for path in collisions:
            print(f"FAIL: DEB path is already RPM-managed: {path}")
        return 1
    print("PASS: DEB payload has no path already listed by the target RPM database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
