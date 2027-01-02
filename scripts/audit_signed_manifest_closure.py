#!/usr/bin/env python3
"""Audit dependency identities and RPM payload presence in an authenticated manifest.

This tool does not authenticate the manifest or RPM signatures. Callers must
first verify those with the workflow's pinned trust inputs. A matching package
name is never treated as proof of an RPM Provides entry; this audit only
checks exact source-manifest identity closure and byte availability.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

try:
    from .rpm_readonly_header import RPMHeaderError, read_rpm_header
except ImportError:
    from rpm_readonly_header import RPMHeaderError, read_rpm_header


class AuditError(ValueError):
    pass


def _identity(row: dict) -> tuple[str, str, str, str]:
    return tuple(str(row.get(key, "")) for key in
                 ("source", "name", "version", "architecture"))


def audit(manifest_path: Path, payload_roots: list[Path]) -> dict:
    manifest = json.loads(manifest_path.read_text())
    rows = manifest.get("packages")
    arch = manifest.get("arch")
    if (not isinstance(rows, list) or not isinstance(arch, str)
            or manifest.get("package_count") != len(rows)):
        raise AuditError("manifest package_count or packages array is invalid")

    by_name: dict[str, list[dict]] = {}
    identities: set[tuple[str, str, str, str]] = set()
    for row in rows:
        key = _identity(row)
        if not all(key) or key in identities:
            raise AuditError("manifest contains incomplete or duplicate package identities")
        identities.add(key)
        if not re.fullmatch(r"[0-9a-f]{64}", str(row.get("deb_sha256", ""))):
            raise AuditError(f"invalid DEB digest for {key}")
        rpm_name = row.get("rpm_filename")
        rpm_digest = row.get("rpm_sha256_signed")
        if (not isinstance(rpm_name, str) or Path(rpm_name).name != rpm_name
                or not re.fullmatch(r"[0-9a-f]{64}", str(rpm_digest or ""))):
            raise AuditError(f"invalid RPM identity for {key}")
        by_name.setdefault(row["name"], []).append(row)

    edges = []
    unresolved = []
    for parent in rows:
        deps = parent.get("dependencies", [])
        if not isinstance(deps, list):
            raise AuditError(f"dependencies is not a list for {_identity(parent)}")
        for dep in deps:
            if not isinstance(dep, dict) or not all(dep.get(k) for k in ("source", "name", "version")):
                raise AuditError(f"malformed exact dependency for {_identity(parent)}")
            choices = [r for r in by_name.get(dep["name"], [])
                       if r["source"] == dep["source"] and r["version"] == dep["version"]
                       and r["architecture"] in {arch, "all"}]
            edge = {"parent": _identity(parent), "dependency":
                    (dep["source"], dep["name"], dep["version"]),
                    "manifest_provider_rows": len(choices)}
            edges.append(edge)
            if not choices:
                unresolved.append(edge)

    payloads = {}
    duplicate_payload_names = []
    for root in payload_roots:
        if not root.is_dir():
            raise AuditError(f"payload root is not a directory: {root}")
        for path in root.rglob("*.rpm"):
            if path.is_symlink() or not path.is_file():
                continue
            payloads.setdefault(path.name, []).append(path)

    package_payloads = []
    for row in rows:
        matches = payloads.get(row["rpm_filename"], [])
        if len(matches) > 1:
            duplicate_payload_names.append(row["rpm_filename"])
            package_payloads.append({"identity": _identity(row), "status": "ambiguous-payload-paths"})
            continue
        if not matches:
            package_payloads.append({"identity": _identity(row), "status": "payload-absent"})
            continue
        path = matches[0]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        item = {
            "identity": _identity(row), "path": str(path),
            "status": "payload-sha256-match" if digest == row["rpm_sha256_signed"]
                     else "payload-sha256-mismatch",
            "expected_sha256": row["rpm_sha256_signed"], "observed_sha256": digest,
            "expected_size": row.get("rpm_size_signed"), "observed_size": path.stat().st_size,
        }
        if digest == row["rpm_sha256_signed"]:
            try:
                header = read_rpm_header(path)
            except RPMHeaderError as error:
                raise AuditError(f"RPM header parse failed for {path}: {error}") from error
            expected_arch = "noarch" if row["architecture"] == "all" else row["architecture"]
            item["rpm_header"] = header
            item["header_identity_matches_manifest"] = (
                header["name"] == row["name"] and header["architecture"] == expected_arch
            )
        package_payloads.append(item)

    counts = {}
    for item in package_payloads:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    header_identity_mismatches = [item for item in package_payloads
                                  if item.get("header_identity_matches_manifest") is False]
    return {
        "schema": "signed-manifest-closure-audit-v1",
        "manifest_arch": arch,
        "manifest_records": len(rows),
        "dependency_edges": len(edges),
        "unresolved_exact_manifest_dependencies": unresolved,
        "payload_status_counts": counts,
        "payload_signatures_verified": False,
        "rpm_headers_parsed_for_hash_matched_payloads": True,
        "header_identity_mismatches": header_identity_mismatches,
        "package_payloads": package_payloads,
        "duplicate_payload_names": duplicate_payload_names,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--payload-root", action="append", default=[], type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = audit(args.manifest, args.payload_root)
    except (AuditError, OSError, json.JSONDecodeError) as error:
        print(f"manifest closure audit failed: {error}", file=sys.stderr)
        return 1
    rendered = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
