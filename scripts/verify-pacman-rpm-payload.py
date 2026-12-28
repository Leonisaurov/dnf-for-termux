#!/usr/bin/env python3
"""Compare Termux prefix payload bytes in a pacman package and converted RPM."""

from __future__ import annotations

import hashlib
import os
import pathlib
import stat
import sys


def manifest(root: pathlib.Path) -> dict[str, tuple[object, ...]]:
    result: dict[str, tuple[object, ...]] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        mode = stat.S_IMODE(path.lstat().st_mode)
        if path.is_symlink():
            result[rel] = ("symlink", mode, os.readlink(path))
        elif path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            result[rel] = ("file", mode, digest)
        elif not path.is_dir():
            raise SystemExit(f"unsupported payload object: {path}")
    return result


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: verify-pacman-rpm-payload.py PACMAN_PREFIX RPM_PREFIX")
    pacman = pathlib.Path(sys.argv[1])
    rpm = pathlib.Path(sys.argv[2])
    left, right = manifest(pacman), manifest(rpm)
    if left != right:
        missing = sorted(left.keys() - right.keys())
        extra = sorted(right.keys() - left.keys())
        changed = sorted(k for k in left.keys() & right.keys() if left[k] != right[k])
        raise SystemExit(
            f"payload differs: missing={missing[:12]} extra={extra[:12]} changed={changed[:12]}"
        )
    print(f"PASS: {len(left)} payload files/symlinks match by path, mode, and content/target")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
