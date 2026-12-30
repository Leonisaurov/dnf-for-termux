#!/usr/bin/env python3
"""Fail closed before recording a signed RPM as an existing runtime baseline.

The caller must separately establish the source package identity and signature.
This script compares the signed RPM header's complete file inventory with a
guest lstat/hash snapshot. It never changes the filesystem or RPM database.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import stat
import sys


@dataclass(frozen=True)
class RpmEntry:
    path: str
    mode: int
    digest: str
    digest_algo: int
    linkto: str
    user: str
    group: str


def read_snapshot(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line:
            continue
        item = line.split("\t", 1)
        if len(item) != 2 or item[0] in result:
            raise ValueError(f"invalid or duplicate snapshot row {number}")
        normalized = PurePosixPath(item[0])
        if not normalized.is_absolute() or ".." in normalized.parts:
            raise ValueError(f"unsafe snapshot path at row {number}: {item[0]}")
        result[item[0]] = item[1]
    return result


def read_rpm(path: Path) -> tuple[str, list[RpmEntry]]:
    try:
        import rpm
    except ImportError as error:
        raise ValueError("python3-rpm is required") from error
    db_path = os.environ.get("RPM_DB_PATH")
    if db_path:
        rpm.addMacro("_dbpath", db_path)
    fd = os.open(path, os.O_RDONLY)
    try:
        header = rpm.TransactionSet().hdrFromFdno(fd)
    except rpm.error as error:
        raise ValueError(f"cannot read RPM header: {error}") from error
    finally:
        os.close(fd)

    def values(tag: int) -> list:
        value = header[tag]
        return list(value) if isinstance(value, (list, tuple)) else [value] if value is not None else []

    paths = values(rpm.RPMTAG_FILENAMES)
    modes = values(rpm.RPMTAG_FILEMODES)
    digests = values(rpm.RPMTAG_FILEDIGESTS)
    links = values(rpm.RPMTAG_FILELINKTOS)
    users = values(rpm.RPMTAG_FILEUSERNAME)
    groups = values(rpm.RPMTAG_FILEGROUPNAME)
    if any(len(rows) != len(paths) for rows in (modes, digests, links, users, groups)):
        raise ValueError("RPM header has incomplete per-file metadata")
    digest_algo = int(header[rpm.RPMTAG_FILEDIGESTALGO] or 0)
    package = f"{header[rpm.RPMTAG_NAME]}-{header[rpm.RPMTAG_EPOCH] or 0}:{header[rpm.RPMTAG_VERSION]}-{header[rpm.RPMTAG_RELEASE]}.{header[rpm.RPMTAG_ARCH]}"
    entries = [
        RpmEntry(str(name), int(mode), str(digest or ""), digest_algo,
                 str(link or ""), str(user or ""), str(group or ""))
        for name, mode, digest, link, user, group in zip(paths, modes, digests, links, users, groups)
    ]
    return package, entries


def validate(entries: list[RpmEntry], observed: dict[str, str],
             runtime_uid: int, runtime_gid: int) -> list[str]:
    errors: list[str] = []
    expected_paths: set[str] = set()
    for entry in entries:
        path = entry.path
        normalized = PurePosixPath(path)
        if not normalized.is_absolute() or ".." in normalized.parts:
            errors.append(f"unsafe RPM path: {path}")
            continue
        if path in expected_paths:
            errors.append(f"duplicate RPM path: {path}")
            continue
        expected_paths.add(path)
        if entry.user != "root" or entry.group != "root":
            errors.append(f"unsupported RPM owner at {path}: {entry.user}:{entry.group}")
            continue
        state = observed.get(path)
        if state is None:
            errors.append(f"RPM path missing from runtime snapshot: {path}")
            continue
        expected_mode = stat.S_IMODE(entry.mode)
        kind = stat.S_IFMT(entry.mode)
        fields = state.split(":", 4)
        if kind == stat.S_IFREG:
            if len(fields) != 5 or fields[0] != "file":
                errors.append(f"type mismatch at {path}: expected regular file, observed {state}")
                continue
            _, mode, uid, gid, digest = fields
            if entry.digest_algo != 8 or not entry.digest:
                errors.append(f"unsupported/missing RPM SHA-256 digest at {path}: algorithm {entry.digest_algo}")
                continue
            if digest != entry.digest:
                errors.append(f"content digest mismatch at {path}")
        elif kind == stat.S_IFDIR:
            if len(fields) != 4 or fields[0] != "directory":
                errors.append(f"type mismatch at {path}: expected directory, observed {state}")
                continue
            _, mode, uid, gid = fields
        elif kind == stat.S_IFLNK:
            if len(fields) != 5 or fields[0] != "symlink":
                errors.append(f"type mismatch at {path}: expected symlink, observed {state}")
                continue
            _, mode, uid, gid, target = fields
            if target != entry.linkto:
                errors.append(f"symlink target mismatch at {path}: {target!r} != {entry.linkto!r}")
        else:
            errors.append(f"unsupported RPM file type at {path}: {kind:o}")
            continue
        try:
            actual_mode, actual_uid, actual_gid = int(mode, 8), int(uid), int(gid)
        except ValueError:
            errors.append(f"malformed runtime stat at {path}: {state}")
            continue
        if actual_mode != expected_mode:
            errors.append(f"mode mismatch at {path}: {actual_mode:04o} != {expected_mode:04o}")
        # The pinned Termux Runtime maps RPM root:root files to its app uid/gid.
        if (actual_uid, actual_gid) != (runtime_uid, runtime_gid):
            errors.append(f"runtime owner mismatch at {path}: {actual_uid}:{actual_gid}")

    missing = sorted(set(observed) - expected_paths)
    if missing:
        errors.append(f"runtime snapshot has {len(missing)} unlisted path(s): {missing[0]}")
    if len(expected_paths) != len(observed):
        errors.append(f"RPM/runtime path count differs: {len(expected_paths)} != {len(observed)}")
    return errors


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: verify-rpm-runtime-baseline.py RPM SNAPSHOT RUNTIME_UID RUNTIME_GID", file=sys.stderr)
        return 2
    try:
        rpm_path, snapshot_path = Path(sys.argv[1]), Path(sys.argv[2])
        runtime_uid, runtime_gid = int(sys.argv[3]), int(sys.argv[4])
        package, entries = read_rpm(rpm_path)
        observed = read_snapshot(snapshot_path)
        errors = validate(entries, observed, runtime_uid, runtime_gid)
    except (OSError, ValueError, TypeError) as error:
        print(f"baseline RPM verification failed: {error}", file=sys.stderr)
        return 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"verified source-bound baseline {package}: {len(entries)} paths match type, mode, mapped owner, digest, and symlink target")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
