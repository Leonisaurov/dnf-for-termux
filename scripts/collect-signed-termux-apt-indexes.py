#!/usr/bin/env python3
"""Fetch x86 Termux package identities only from pinned-key signed indexes.

This does not download DEBs. A source is listed as verified only after its
InRelease signature matches the configured key and the Packages bytes match
the SHA256 and size in that signed Release. Failed configured sources remain
explicit in the output and make metadata coverage incomplete.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(ROOT / "config/termux-apt-sources.json"))
    parser.add_argument("--arch", default="x86_64")
    parser.add_argument("--output", required=True)
    parser.add_argument("--evidence-dir")
    args = parser.parse_args()
    config_path = Path(args.config)
    config = json.loads(config_path.read_text())
    source_rows = []
    for source_id, source in sorted(config["sources"].items()):
        if args.arch not in source.get("architectures", []):
            continue
        result = {"source": source_id, "abi": source.get("abi"),
                  "default_enabled": bool(source.get("default_enabled")),
                  "configured_key_fingerprint": source.get("key_fingerprint"),
                  "state": "unavailable", "package_count": 0, "packages": []}
        try:
            snapshot_dir = Path(args.evidence_dir) if args.evidence_dir else None
            packages, verified = CANARY.source_packages(
                source_id, source, args.arch, config_path.parent, snapshot_dir=snapshot_dir
            )
            if snapshot_dir is not None:
                # Retain the compact signed InRelease envelope. The much larger
                # Packages body is represented by parsed rows plus its signed
                # SHA256/size; it is not needed as a second raw index copy.
                package_bytes = snapshot_dir / source_id / "Packages"
                if package_bytes.exists():
                    package_bytes.unlink()
            result.update({
                "state": "verified",
                "key_fingerprint": verified["key_fingerprint"],
                "inrelease_url": verified["inrelease_url"],
                "inrelease_sha256": verified["inrelease_sha256"],
                "index_url": verified["index_url"],
                "index_relative_path": verified["index_relative_path"],
                "index_sha256": verified["index_sha256"],
                "index_size": verified["index_size"],
                "release_fields": verified["release_fields"],
                "package_count": len(packages),
                "packages": [{
                    "name": row["Package"], "version": row["Version"],
                    "architecture": row["Architecture"], "sha256": row["SHA256"].lower(),
                    "size": int(row["Size"]), "filename": row["Filename"],
                } for row in packages],
            })
        except Exception as error:  # Record unavailable, never trust partial rows.
            result["error"] = f"{type(error).__name__}: {error}"
        source_rows.append(result)
    verified_sources = [row for row in source_rows if row["state"] == "verified"]
    output = {
        "schema": 1, "architecture": args.arch,
        "source_registry": config["source_registry"],
        "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "metadata_coverage_complete": len(verified_sources) == len(source_rows),
        "configured_source_count": len(source_rows),
        "verified_source_count": len(verified_sources),
        "source_results": source_rows,
    }
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(output, sort_keys=True, indent=2) + "\n")
    for row in source_rows:
        if row["state"] == "verified":
            print(f"verified {row['source']}: {row['package_count']} packages; "
                  f"InRelease {row['inrelease_sha256']}; Packages {row['index_sha256']}")
        else:
            print(f"unavailable {row['source']}: {row['error']}")
    print(f"metadata coverage: {len(verified_sources)}/{len(source_rows)} configured x86_64 sources verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
