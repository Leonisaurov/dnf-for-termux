#!/usr/bin/env python3
"""Require an isolated GPG keyring to contain one pinned primary key."""

import argparse
import subprocess
import sys


def primary_fingerprints(homedir: str) -> list[str]:
    result = subprocess.run(
        ["gpg", "--homedir", homedir, "--batch", "--with-colons", "--fingerprint", "--list-keys"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or "could not inspect GPG keyring")
    fingerprints: list[str] = []
    awaiting_primary_fingerprint = False
    for line in result.stdout.splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            awaiting_primary_fingerprint = True
        elif fields[0] == "sub":
            awaiting_primary_fingerprint = False
        elif fields[0] == "fpr" and awaiting_primary_fingerprint:
            fingerprints.append(fields[9])
            awaiting_primary_fingerprint = False
    return fingerprints


def verify(homedir: str, expected: str) -> None:
    found = primary_fingerprints(homedir)
    if found != [expected.upper()]:
        raise ValueError(
            f"expected exactly pinned primary key {expected.upper()}, found {found}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--homedir", required=True)
    parser.add_argument("--fingerprint", required=True)
    args = parser.parse_args()
    try:
        verify(args.homedir, args.fingerprint)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
