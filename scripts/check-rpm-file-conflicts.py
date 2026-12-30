#!/usr/bin/env python3
"""Fail closed on unsafe RPM file collisions before populating a rootfs."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import stat
import sys
from typing import Iterable


@dataclass(frozen=True)
class FileEntry:
    path: str
    mode: int
    digest: str = ""
    digest_algo: int = 0
    linkto: str = ""
    user: str = ""
    group: str = ""

    @property
    def kind(self) -> int:
        return stat.S_IFMT(self.mode)


class ConflictError(ValueError):
    pass


def check_conflicts(packages: Iterable[tuple[str, Iterable[FileEntry]]]) -> tuple[list[str], int]:
    """Return allowed directory and identical-file collision counts."""
    owners: dict[str, tuple[str, FileEntry]] = {}
    directory_collisions: list[str] = []
    identical_file_collisions = 0
    for package, entries in packages:
        for entry in entries:
            normalized = PurePosixPath(entry.path)
            if not normalized.is_absolute() or ".." in normalized.parts:
                raise ConflictError(f"unsafe RPM package path: {entry.path}")
            previous = owners.get(entry.path)
            if previous is None:
                owners[entry.path] = (package, entry)
                continue
            previous_package, previous_entry = previous
            if stat.S_ISDIR(previous_entry.mode) and stat.S_ISDIR(entry.mode):
                if (previous_entry.mode, previous_entry.user, previous_entry.group) != (
                    entry.mode, entry.user, entry.group
                ):
                    raise ConflictError(
                        f"shared directory metadata conflict at {entry.path}: "
                        f"{previous_package} mode={previous_entry.mode:o} "
                        f"owner={previous_entry.user}:{previous_entry.group} vs {package} "
                        f"mode={entry.mode:o} owner={entry.user}:{entry.group}"
                    )
                directory_collisions.append(
                    f"{entry.path}: {previous_package} and {package} "
                    f"mode={entry.mode:o} owner={entry.user}:{entry.group}"
                )
                continue
            if previous_entry.kind != entry.kind:
                raise ConflictError(
                    f"path type collision at {entry.path}: {previous_package} ({previous_entry.kind:#o}) "
                    f"vs {package} ({entry.kind:#o})"
                )
            common_metadata = (
                previous_entry.mode == entry.mode
                and previous_entry.user == entry.user
                and previous_entry.group == entry.group
            )
            if stat.S_ISREG(entry.mode):
                identical_content = (
                    bool(previous_entry.digest and entry.digest)
                    and previous_entry.digest_algo == entry.digest_algo
                    and previous_entry.digest == entry.digest
                )
            elif stat.S_ISLNK(entry.mode):
                identical_content = bool(previous_entry.linkto and entry.linkto) and previous_entry.linkto == entry.linkto
            else:
                identical_content = False
            if not (common_metadata and identical_content):
                raise ConflictError(
                    f"non-identical file collision at {entry.path}: {previous_package} vs {package}"
                )
            identical_file_collisions += 1
    return directory_collisions, identical_file_collisions


def read_rpm(path: Path) -> tuple[str, list[FileEntry]]:
    try:
        import rpm
    except ImportError as error:
        raise ConflictError("python3-rpm is required for the file collision preflight") from error
    # Read and verify RPM headers against the same key database used by the
    # generator's preceding rpm -K checks, without importing into host /var.
    rpm.addMacro("_dbpath", str(Path.home() / "rpmdb"))
    fd = os.open(path, os.O_RDONLY)
    try:
        header = rpm.TransactionSet().hdrFromFdno(fd)
    except rpm.error as error:
        raise ConflictError(f"could not read verified RPM header {path}: {error}") from error
    finally:
        os.close(fd)

    def values(tag: int) -> list:
        result = header[tag]
        return list(result) if isinstance(result, (list, tuple)) else [result] if result is not None else []

    paths = values(rpm.RPMTAG_FILENAMES)
    modes = values(rpm.RPMTAG_FILEMODES)
    digests = values(rpm.RPMTAG_FILEDIGESTS)
    links = values(rpm.RPMTAG_FILELINKTOS)
    users = values(rpm.RPMTAG_FILEUSERNAME)
    groups = values(rpm.RPMTAG_FILEGROUPNAME)
    # Empty transitional/meta packages can validly carry no file tags;
    # inconsistent partial metadata for a non-empty payload still fails.
    if any(len(items) != len(paths) for items in (modes, digests, links, users, groups)):
        raise ConflictError(f"incomplete file metadata in {path}")
    digest_algo = header[rpm.RPMTAG_FILEDIGESTALGO] or 0
    package = f"{header[rpm.RPMTAG_NAME]}-{header[rpm.RPMTAG_VERSION]}-{header[rpm.RPMTAG_RELEASE]} ({path.name})"
    entries = [
        FileEntry(str(name), int(mode), str(digest or ""), int(digest_algo), str(link or ""), str(user or ""), str(group or ""))
        for name, mode, digest, link, user, group in zip(paths, modes, digests, links, users, groups)
    ]
    return package, entries


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: check-rpm-file-conflicts.py RPM...", file=sys.stderr)
        return 2
    try:
        packages = [read_rpm(Path(path)) for path in sys.argv[1:]]
        dirs, identical = check_conflicts(packages)
    except (OSError, ConflictError, TypeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for detail in dirs:
        print(f"allowed shared directory: {detail}")
    print(f"RPM file preflight passed: {len(dirs)} shared directories, {identical} identical shared files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
