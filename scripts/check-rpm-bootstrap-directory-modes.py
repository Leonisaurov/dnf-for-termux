#!/usr/bin/env python3
"""Fail closed when an x86 catalog RPM would change baseline directory metadata."""

from __future__ import annotations

from pathlib import Path
import os
import sys


def check_entries(package: str, rows: list[tuple[str, int, str, str]], baseline: dict[str, int]) -> list[str]:
    errors = []
    for path, mode, user, group in rows:
        expected = baseline.get(path)
        if expected is None:
            continue
        if mode & 0o170000 != 0o040000:
            errors.append(f"{package}: baseline path {path} is not a directory (mode {mode:o})")
            continue
        if mode & 0o7777 != expected:
            errors.append(f"{package}: {path} mode {mode & 0o7777:04o}, bootstrap baseline {expected:04o}")
        if user != "root" or group != "root":
            errors.append(f"{package}: {path} owner {user}:{group}, bootstrap baseline root:root")
    return errors


def tag_values(value: object) -> list:
    """Normalize python-rpm scalar and array tag values without splitting strings."""
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value] if value is not None else []


def read_rpm(path: Path) -> tuple[str, list[tuple[str, int, str, str]]]:
    try:
        import rpm
    except ImportError as error:
        raise RuntimeError("python3-rpm is required for the bootstrap directory header gate") from error
    db_path = os.environ.get("RPM_DB_PATH")
    if db_path:
        rpm.addMacro("_dbpath", db_path)
    fd = path.open("rb")
    try:
        header = rpm.TransactionSet().hdrFromFdno(fd.fileno())
    finally:
        fd.close()
    names = tag_values(header[rpm.RPMTAG_FILENAMES])
    modes = tag_values(header[rpm.RPMTAG_FILEMODES])
    users = tag_values(header[rpm.RPMTAG_FILEUSERNAME])
    groups = tag_values(header[rpm.RPMTAG_FILEGROUPNAME])
    # Empty transitional/meta packages legitimately have no file tags. A
    # partially populated file list remains a hard error.
    if any(len(v) != len(names) for v in (modes, users, groups)):
        raise RuntimeError(f"incomplete RPM file metadata: {path}")
    package = f"{header[rpm.RPMTAG_NAME]}-{header[rpm.RPMTAG_VERSION]}-{header[rpm.RPMTAG_RELEASE]}.{header[rpm.RPMTAG_ARCH]}"
    return package, [(str(n), int(m), str(u), str(g)) for n, m, u, g in zip(names, modes, users, groups)]


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: check-rpm-bootstrap-directory-modes.py POLICY.tsv RPM...", file=sys.stderr)
        return 2
    policy = Path(sys.argv[1])
    baseline = {}
    for number, line in enumerate(policy.read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        mode, path = line.split("\t")
        if path in baseline:
            raise RuntimeError(f"duplicate baseline path at row {number}: {path}")
        baseline[path] = int(mode, 8)
    total = claims = 0
    for filename in sys.argv[2:]:
        package, rows = read_rpm(Path(filename))
        total += 1
        errors = check_entries(package, rows, baseline)
        claims += sum(path in baseline for path, *_ in rows)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
    print(f"bootstrap directory header gate passed: {total} RPMs, {claims} baseline directory claims, {len(baseline)} pinned paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
