#!/usr/bin/env python3
"""Select exact remaining guest DPKG overlaps from a verified live APT snapshot.

This stage only plans bounded candidate inputs. It never asserts payload
equivalence and never modifies an RPM database or the guest filesystem.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


ALREADY_QUALIFIED = {"libmd", "termux-licenses"}
REMAINING_NAMES = {
    "aosp-libs", "aosp-utils", "apt", "dpkg", "gpgv", "termux-keyring", "xxhash",
}


def prepare(inventory: dict[str, Any], indexes: dict[str, Any]) -> dict[str, Any]:
    if inventory.get("architecture") != "x86_64":
        raise ValueError("guest overlap inventory is not x86_64")

    results = indexes.get("source_results")
    if not isinstance(results, list):
        raise ValueError("signed source snapshot has no source_results list")
    verified_sources: dict[str, dict[str, Any]] = {}
    for item in results:
        if item.get("state") != "verified":
            continue
        source_name = item.get("source")
        if not source_name or source_name in verified_sources:
            raise ValueError(f"duplicate or empty verified source identity: {source_name!r}")
        verified_sources[source_name] = item
    rows_by_identity: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for source_name, source in verified_sources.items():
        for row in source.get("packages", []):
            key = (row.get("name", ""), str(row.get("version", "")), row.get("architecture", ""))
            rows_by_identity.setdefault(key, []).append({**row, "source": source_name,
                "source_key_fingerprint": source.get("key_fingerprint"),
                "inrelease_sha256": source.get("inrelease_sha256"),
                "index_sha256": source.get("index_sha256"),
                "index_size": source.get("index_size")})

    candidates = []
    holds = []
    seen = set()
    for name in sorted(REMAINING_NAMES):
        matches = [row for row in inventory.get("packages", []) if row.get("name") == name]
        if len(matches) != 1:
            holds.append({"name": name, "reason": f"guest inventory has {len(matches)} rows for this expected name"})
            continue
        guest = matches[0]
        if guest.get("classification") != "candidate_for_exact_payload_validation":
            holds.append({"name": name, "reason": f"guest inventory classification is {guest.get('classification')}"})
            continue
        if guest.get("payload_equivalence_verified") is not False:
            raise ValueError(f"inventory prematurely claims payload equivalence for {name}")
        source_matches = guest.get("current_signed_source_matches")
        if not isinstance(source_matches, list) or len(source_matches) != 1:
            holds.append({"name": name, "reason": "current signed source identity is missing or ambiguous"})
            continue
        source_row = source_matches[0]
        identity = (name, str(guest.get("version")), guest.get("architecture"))
        rows = rows_by_identity.get(identity, [])
        exact = [row for row in rows if row.get("source") == source_row.get("source")
                 and row.get("sha256") == source_row.get("sha256")
                 and row.get("filename") == source_row.get("filename")
                 and row.get("size") == source_row.get("size")]
        if len(exact) != 1:
            holds.append({"name": name, "reason": f"verified live index has {len(exact)} matching rows for guest identity"})
            continue
        row = exact[0]
        if row.get("source_key_fingerprint") != source_row.get("source_key_fingerprint"):
            raise ValueError(f"source-key identity mismatch for {name}")
        for key in ("sha256", "index_sha256", "inrelease_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(row.get(key, ""))):
                raise ValueError(f"missing or malformed {key} for {name}")
        if not isinstance(row.get("size"), int) or row["size"] <= 0:
            raise ValueError(f"invalid signed package size for {name}")
        if not row.get("filename", "").startswith("pool/") or ".." in Path(row["filename"]).parts:
            raise ValueError(f"unsafe signed package filename for {name}")
        if name in ALREADY_QUALIFIED:
            raise ValueError(f"already-qualified package unexpectedly entered remaining batch: {name}")
        if name in seen:
            raise ValueError(f"duplicate planned identity for {name}")
        seen.add(name)
        candidates.append({
            "name": name,
            "version": str(guest["version"]),
            "architecture": guest["architecture"],
            "source": row["source"],
            "source_key_fingerprint": row["source_key_fingerprint"],
            "inrelease_sha256": row["inrelease_sha256"],
            "index_sha256": row["index_sha256"],
            "index_size": row["index_size"],
            "filename": row["filename"],
            "size": row["size"],
            "sha256": row["sha256"],
            "payload_equivalence_verified": False,
        })

    return {
        "schema": 1,
        "architecture": "x86_64",
        "already_qualified_names_excluded": sorted(ALREADY_QUALIFIED),
        "expected_remaining_names": sorted(REMAINING_NAMES),
        "candidate_count": len(candidates),
        "held_count": len(holds),
        "candidates": candidates,
        "holds": holds,
        "payload_equivalence_verified": False,
        "writes_performed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("signed_indexes", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = prepare(json.loads(args.inventory.read_text()), json.loads(args.signed_indexes.read_text()))
        args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    except (OSError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    print(f"planned {result['candidate_count']} exact current identities; held {result['held_count']}; payload equivalence not claimed; writes performed: no")
    for candidate in result["candidates"]:
        print(f"candidate {candidate['name']} {candidate['version']} {candidate['architecture']} {candidate['source']} {candidate['sha256']}")
    for hold in result["holds"]:
        print(f"held {hold['name']}: {hold['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
