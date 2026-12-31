#!/usr/bin/env python3
"""Fail unless selected filesystem paths are byte-for-byte state-equivalent."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def load_snapshot(path: Path) -> dict[str, dict[str, object]]:
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or value.get("schema") != 1:
        raise ValueError(f"{path}: unsupported snapshot schema")
    paths = value.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ValueError(f"{path}: paths must be a non-empty object")
    result: dict[str, dict[str, object]] = {}
    for path_name, state in paths.items():
        if not isinstance(path_name, str) or not path_name.startswith("/"):
            raise ValueError(f"{path}: snapshot path is not absolute: {path_name!r}")
        if ".." in Path(path_name).parts:
            raise ValueError(f"{path}: snapshot path escapes its root: {path_name!r}")
        if not isinstance(state, dict) or state.get("type") not in {
            "absent", "directory", "file", "symlink"
        }:
            raise ValueError(f"{path}: invalid state for {path_name}: {state!r}")
        kind = state["type"]
        fields = {
            "absent": {"type"},
            "directory": {"type", "mode", "uid", "gid"},
            "file": {"type", "mode", "uid", "gid", "size", "sha256"},
            "symlink": {"type", "uid", "gid", "target"},
        }[kind]
        if set(state) != fields:
            raise ValueError(f"{path}: invalid fields for {kind} {path_name}: {state!r}")
        if kind in {"directory", "file"} and (
            not isinstance(state["mode"], int) or not 0 <= state["mode"] <= 0o7777
        ):
            raise ValueError(f"{path}: invalid mode for {path_name}")
        if kind in {"directory", "file", "symlink"}:
            if any(not isinstance(state[key], int) or state[key] < 0 for key in ("uid", "gid")):
                raise ValueError(f"{path}: invalid owner for {path_name}")
        if kind == "file" and (
            not isinstance(state["size"], int) or state["size"] < 0
            or not isinstance(state["sha256"], str)
            or len(state["sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in state["sha256"])
        ):
            raise ValueError(f"{path}: invalid file identity for {path_name}")
        if kind == "symlink" and not isinstance(state["target"], str):
            raise ValueError(f"{path}: invalid symlink target for {path_name}")
        result[path_name] = state
    return result


def compare(before: dict[str, dict[str, object]], after: dict[str, dict[str, object]]) -> list[str]:
    differences = []
    for path_name in sorted(set(before) | set(after)):
        old, new = before.get(path_name), after.get(path_name)
        if old != new:
            differences.append(f"{path_name}: before={old!r}; after={new!r}")
    return differences


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    args = parser.parse_args()
    try:
        differences = compare(load_snapshot(args.before), load_snapshot(args.after))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"FAIL: invalid directory lifecycle snapshot: {error}", file=sys.stderr)
        return 2
    if differences:
        for difference in differences:
            print(f"FAIL: filesystem state changed: {difference}")
        return 1
    print("PASS: selected path types, symlink targets, bytes, modes, and owners match before and after.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
