#!/usr/bin/env python3
"""Temporary-root provenance journal and read-only directory cleanup planner.

This is an experiment, not an RPM hook. The only method that can attest to
creation is ``create_for_test_transaction``: it performs mkdir itself after a
durable intent. RPM's implicit unpack-time mkdir does not call this method and
must therefore remain ineligible for cleanup.
"""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import errno
import json
import os
from pathlib import Path
import secrets
import stat
from typing import Any


class JournalError(RuntimeError):
    pass


class ImplicitDirectoryJournal:
    SCHEMA = 1

    def __init__(self, root: Path, journal: Path, key: bytes):
        self.root = root
        self.journal = journal
        if len(key) < 32:
            raise ValueError("journal authentication key must be at least 32 bytes")
        self._key = key
        root_stat = os.lstat(root)
        if not stat.S_ISDIR(root_stat.st_mode):
            raise JournalError("test root must be a real directory")
        self._root_identity = {"dev": root_stat.st_dev, "ino": root_stat.st_ino}
        self._root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def close(self) -> None:
        if self._root_fd is not None:
            os.close(self._root_fd)
            self._root_fd = None

    def __enter__(self) -> "ImplicitDirectoryJournal":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _canonical(value: Any) -> bytes:
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

    def _mac(self, payload: dict[str, Any]) -> str:
        return hmac.new(self._key, self._canonical(payload), hashlib.sha256).hexdigest()

    @staticmethod
    def _safe_relative(path: str) -> tuple[str, ...]:
        if not isinstance(path, str) or not path or path.startswith("/") or "\x00" in path:
            raise JournalError("path must be a non-empty root-relative path")
        parts = tuple(path.split("/"))
        if any(part in {"", ".", ".."} for part in parts):
            raise JournalError("path has an empty, dot, or parent component")
        return parts

    def _parent_fd(self, parts: tuple[str, ...]) -> tuple[int, str]:
        fd = os.dup(self._root_fd)
        try:
            for component in parts[:-1]:
                child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd, parts[-1]
        except BaseException:
            os.close(fd)
            raise

    def _lstat(self, relative: str) -> os.stat_result:
        parts = self._safe_relative(relative)
        parent, name = self._parent_fd(parts)
        try:
            return os.stat(name, dir_fd=parent, follow_symlinks=False)
        finally:
            os.close(parent)

    def _identity(self, relative: str) -> dict[str, int]:
        info = self._lstat(relative)
        if not stat.S_ISDIR(info.st_mode):
            raise JournalError("target is not a real directory")
        return {
            "dev": info.st_dev, "ino": info.st_ino, "mode": stat.S_IMODE(info.st_mode),
            "uid": info.st_uid, "gid": info.st_gid, "ctime_ns": info.st_ctime_ns,
        }

    def _empty(self, relative: str) -> bool:
        parts = self._safe_relative(relative)
        parent, name = self._parent_fd(parts)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                return not os.listdir(fd)
            finally:
                os.close(fd)
        finally:
            os.close(parent)

    def _lock(self) -> int:
        lock_path = self.journal.with_name(self.journal.name + ".lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def _read(self) -> dict[str, Any]:
        try:
            fd = os.open(self.journal, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise JournalError("journal is not a regular file")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    raw = stream.read()
            finally:
                os.close(fd)
        except FileNotFoundError as error:
            raise JournalError("journal missing") from error
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise JournalError("journal symlink rejected") from error
            raise
        try:
            envelope = json.loads(raw)
            if not isinstance(envelope, dict) or set(envelope) != {"payload", "hmac_sha256"}:
                raise ValueError("invalid journal envelope")
            payload, supplied = envelope["payload"], envelope["hmac_sha256"]
        except (ValueError, KeyError, TypeError) as error:
            raise JournalError("journal malformed") from error
        if not isinstance(payload, dict) or not isinstance(supplied, str) or not hmac.compare_digest(
            supplied, self._mac(payload)
        ):
            raise JournalError("journal authentication failed")
        if payload.get("schema") != self.SCHEMA or payload.get("root") != self._root_identity:
            raise JournalError("journal schema/root identity mismatch")
        if set(payload) != {"schema", "root", "transactions", "directories"}:
            raise JournalError("journal payload fields are invalid")
        if not isinstance(payload["transactions"], dict) or not isinstance(payload["directories"], dict):
            raise JournalError("journal transaction/directory maps are invalid")
        for transaction, state in payload["transactions"].items():
            if (not isinstance(transaction, str) or not isinstance(state, dict)
                    or set(state) != {"package", "state"}
                    or not isinstance(state["package"], str)
                    or not isinstance(state["state"], str)
                    or state["state"] not in {"active", "committed", "failed"}):
                raise JournalError("journal contains an invalid transaction record")
        for relative, record in payload["directories"].items():
            try:
                self._safe_relative(relative)
            except JournalError as error:
                raise JournalError("journal contains an unsafe directory path") from error
            if (not isinstance(relative, str) or not isinstance(record, dict)
                    or set(record) != {"state", "creator", "package", "initial", "owners", "released", "identity"}
                    or not isinstance(record["state"], str)
                    or record["state"] not in {"intent", "incomplete-intent", "created-by-test-callback"}
                    or not isinstance(record["creator"], str)
                    or not isinstance(record["package"], str)
                    or record["initial"] != "absent"
                    or not isinstance(record["owners"], list)
                    or not all(isinstance(owner, str) for owner in record["owners"])
                    or not isinstance(record["released"], dict)
                    or not all(isinstance(owner, str) and isinstance(tx, str)
                               for owner, tx in record["released"].items())):
                raise JournalError("journal contains an invalid directory record")
            if record["state"] == "created-by-test-callback":
                identity = record["identity"]
                if (not isinstance(identity, dict)
                        or set(identity) != {"dev", "ino", "mode", "uid", "gid", "ctime_ns"}
                        or any(not isinstance(item, int) or item < 0 for item in identity.values())):
                    raise JournalError("journal contains an invalid directory identity")
            elif record["identity"] is not None:
                raise JournalError("unattested directory has an identity")
        return payload

    def _write(self, payload: dict[str, Any]) -> None:
        encoded = self._canonical({"payload": payload, "hmac_sha256": self._mac(payload)})
        temp = self.journal.with_name(self.journal.name + ".tmp-" + secrets.token_hex(8))
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=True) as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.journal)
            parent_fd = os.open(self.journal.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        finally:
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass

    def _mutate(self, function) -> None:
        lock = self._lock()
        try:
            payload = self._read()
            function(payload)
            self._write(payload)
        finally:
            os.close(lock)

    def initialize(self) -> None:
        lock = self._lock()
        try:
            if self.journal.exists():
                self._read()
                return
            payload = {"schema": self.SCHEMA, "root": self._root_identity,
                       "transactions": {}, "directories": {}}
            self._write(payload)
        finally:
            os.close(lock)

    def start_transaction(self, transaction: str, package: str) -> None:
        if not transaction or not package:
            raise JournalError("transaction and package identities are required")
        def update(payload):
            if transaction in payload["transactions"]:
                raise JournalError("transaction identity already exists")
            payload["transactions"][transaction] = {"package": package, "state": "active"}
        self._mutate(update)

    def begin_directory_intent(self, transaction: str, package: str, relative: str) -> None:
        self._safe_relative(relative)
        def update(payload):
            tx = payload["transactions"].get(transaction)
            if not tx or tx != {"package": package, "state": "active"}:
                raise JournalError("transaction/package is not active")
            if relative in payload["directories"]:
                raise JournalError("directory already journaled")
            try:
                self._lstat(relative)
            except FileNotFoundError:
                pass
            else:
                raise JournalError("pre-existing path can never be cleanup-eligible")
            payload["directories"][relative] = {
                "state": "intent", "creator": transaction, "package": package,
                "initial": "absent", "owners": [package], "released": {}, "identity": None,
            }
        self._mutate(update)

    def create_for_test_transaction(self, transaction: str, package: str, relative: str,
                                    mode: int = 0o755) -> None:
        """Test-only callback model: durable intent, then this method's mkdir."""
        self.begin_directory_intent(transaction, package, relative)
        parts = self._safe_relative(relative)
        parent, name = self._parent_fd(parts)
        try:
            os.mkdir(name, mode, dir_fd=parent)
            os.fsync(parent)
        finally:
            os.close(parent)
        identity = self._identity(relative)
        def attest(payload):
            record = payload["directories"].get(relative)
            if not record or record["creator"] != transaction or record["state"] != "intent":
                raise JournalError("creation intent changed before attestation")
            record["identity"] = identity
            record["state"] = "created-by-test-callback"
        self._mutate(attest)

    def add_shared_owner(self, relative: str, transaction: str, package: str) -> None:
        def update(payload):
            tx = payload["transactions"].get(transaction)
            record = payload["directories"].get(relative)
            if not tx or tx != {"package": package, "state": "active"}:
                raise JournalError("owner transaction/package is not active")
            if not record or record["state"] != "created-by-test-callback":
                raise JournalError("no authenticated test-created directory")
            if package in record["owners"]:
                raise JournalError("duplicate directory owner")
            if self._identity(relative)["ino"] != record["identity"]["ino"]:
                raise JournalError("directory inode changed")
            record["owners"].append(package)
            record["released"].pop(package, None)
        self._mutate(update)

    def finish_transaction(self, transaction: str, success: bool) -> None:
        def update(payload):
            tx = payload["transactions"].get(transaction)
            if not tx or tx["state"] != "active":
                raise JournalError("transaction is not active")
            tx["state"] = "committed" if success else "failed"
            for record in payload["directories"].values():
                if record["creator"] == transaction and record["state"] == "intent":
                    record["state"] = "incomplete-intent"
        self._mutate(update)

    def release_owner_after_test_erase(self, relative: str, transaction: str, package: str) -> None:
        """Record an externally completed test erase; never removes a path."""
        def update(payload):
            tx = payload["transactions"].get(transaction)
            record = payload["directories"].get(relative)
            if not tx or tx != {"package": package, "state": "active"}:
                raise JournalError("erase transaction/package is not active")
            if not record or record["state"] != "created-by-test-callback":
                raise JournalError("directory lacks authenticated creation")
            if package not in record["owners"]:
                raise JournalError("package is not a recorded owner")
            current = self._identity(relative)
            if current["dev"] != record["identity"]["dev"] or current["ino"] != record["identity"]["ino"]:
                raise JournalError("directory inode changed")
            record["owners"].remove(package)
            record["released"][package] = transaction
            record["identity"] = current
        self._mutate(update)

    def plan_cleanup(self, relative: str, rpm_owners: list[str] | None) -> tuple[bool, str]:
        """Return conservative eligibility only. This function never unlinks."""
        try:
            payload = self._read()
            record = payload["directories"].get(relative)
            if record is None:
                return False, "no authenticated provenance record"
            if record.get("state") != "created-by-test-callback" or record.get("initial") != "absent":
                return False, "creation was not attested by the test callback"
            if any(tx.get("state") == "active" and tx.get("package") in record.get("owners", [])
                   for tx in payload["transactions"].values()):
                return False, "active transaction may still own directory"
            if rpm_owners is None:
                return False, "RPM ownership is unverified"
            if rpm_owners or record.get("owners"):
                return False, "package owner remains"
            for package, transaction in record.get("released", {}).items():
                release_tx = payload["transactions"].get(transaction)
                if not release_tx or release_tx.get("package") != package or release_tx.get("state") != "committed":
                    return False, "owner release transaction did not complete successfully"
            creator_tx = payload["transactions"].get(record.get("creator"))
            if not creator_tx or creator_tx.get("state") != "committed":
                return False, "creator transaction did not complete successfully"
            current = self._identity(relative)
            if current != record.get("identity"):
                return False, "directory identity is stale or changed"
            if not self._empty(relative):
                return False, "directory is not empty"
            return True, "eligible for a separately reviewed cleanup operation"
        except (JournalError, OSError) as error:
            return False, str(error)
