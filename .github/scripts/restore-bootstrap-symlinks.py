#!/usr/bin/env python3
"""Apply Termux bootstrap SYMLINKS.txt entries under one prefix."""

from __future__ import annotations

import os
from pathlib import Path
import sys

PREFIX = "/data/data/com.termux/files/usr"
SEPARATOR = "←"


def inside_prefix(path: Path, prefix: Path) -> bool:
    return os.path.commonpath((str(prefix), str(path))) == str(prefix)


def restore(list_path: Path, prefix: Path) -> int:
    prefix = prefix.resolve()
    count = 0
    for number, raw in enumerate(list_path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw or raw.count(SEPARATOR) != 1:
            raise ValueError(f"invalid SYMLINKS.txt entry at line {number}")
        target, relative_link = raw.split(SEPARATOR)
        if not target or not relative_link:
            raise ValueError(f"empty target or path at line {number}")
        link_parts = Path(relative_link).parts
        if Path(relative_link).is_absolute() or any(part in ("", ".", "..") for part in link_parts):
            raise ValueError(f"unsafe bootstrap symlink path at line {number}: {relative_link}")
        link = prefix.joinpath(*link_parts)
        if not inside_prefix(link, prefix):
            raise ValueError(f"bootstrap symlink path escapes prefix at line {number}")
        if target.startswith("/"):
            if not target.startswith(PREFIX + "/"):
                raise ValueError(f"absolute bootstrap symlink target is outside Termux PREFIX at line {number}")
        else:
            resolved_target = Path(os.path.normpath(str(link.parent / target)))
            if not inside_prefix(resolved_target, prefix):
                raise ValueError(f"relative bootstrap symlink target escapes prefix at line {number}")
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() and os.readlink(link) == target:
            count += 1
            continue
        if link.is_dir() and not link.is_symlink():
            raise ValueError(f"bootstrap symlink would replace a directory: {relative_link}")
        if link.exists() or link.is_symlink():
            link.unlink()
        os.symlink(target, link)
        count += 1
    return count


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: restore-bootstrap-symlinks.py SYMLINKS.txt PREFIX", file=sys.stderr)
        return 2
    try:
        count = restore(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"Restored {count} Termux bootstrap symlinks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
