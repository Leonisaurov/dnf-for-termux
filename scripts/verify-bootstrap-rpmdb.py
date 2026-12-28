#!/usr/bin/env python3
"""Fail-closed checks for the RPM SQLite database shipped in a bootstrap ZIP."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


class RpmdbError(RuntimeError):
    pass


def verify(database: Path, rpm_count: int) -> int:
    if database.name != "rpmdb.sqlite":
        raise RpmdbError(f"unexpected RPM database filename: {database.name}")
    if not database.is_file() or database.stat().st_size == 0:
        raise RpmdbError(f"missing or empty RPM database: {database}")
    if database.with_name("Packages.sqlite").exists():
        raise RpmdbError("stale Packages.sqlite is present; expected rpmdb.sqlite backend only")
    for suffix in ("-wal", "-shm"):
        sidecar = database.with_name(database.name + suffix)
        if sidecar.exists():
            raise RpmdbError(f"RPM database sidecar remains after checkpoint: {sidecar.name}")

    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RpmdbError(f"RPM database integrity_check failed: {integrity}")
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "Packages" not in tables:
                raise RpmdbError("RPM database has no Packages table")
            package_count = connection.execute("SELECT count(*) FROM Packages").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise RpmdbError(f"cannot read RPM database {database}: {error}") from error

    if package_count <= 0:
        raise RpmdbError("RPM database contains no installed packages")
    if package_count != rpm_count:
        raise RpmdbError(
            f"RPM database package count {package_count} does not match rpm -qa count {rpm_count}"
        )
    return package_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--rpm-count", type=int, required=True)
    args = parser.parse_args()
    try:
        count = verify(args.database, args.rpm_count)
    except RpmdbError as error:
        parser.error(str(error))
    print(f"Verified extracted RPM SQLite database: {count} Packages rows; integrity_check=ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
