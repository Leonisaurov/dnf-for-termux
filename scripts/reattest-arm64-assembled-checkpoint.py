#!/usr/bin/env python3
"""Roll an already verified ARM64 union checkpoint onto a fresh signed inventory."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


class ReattestError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def identity(row: dict) -> tuple[str, str, str, str, str]:
    return (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])


def reattest(checkpoint_path: Path, inventory_path: Path, manifest_path: Path,
             cache_root: Path, signed_root: Path, converter_identity: str,
             output_path: Path) -> dict:
    checkpoint = json.loads(checkpoint_path.read_text())
    inventory = json.loads(inventory_path.read_text())
    manifest = json.loads(manifest_path.read_text())
    if any(row.get("arch") != "aarch64" for row in (checkpoint, inventory, manifest)):
        raise ReattestError("assembled checkpoint, inventory, and manifest must all be aarch64")
    if (checkpoint.get("source_registry") != inventory.get("source_registry")
            or manifest.get("source_registry") != inventory.get("source_registry")):
        raise ReattestError("source registry differs across verified inputs")
    if checkpoint.get("converter_sha256") != manifest.get("converter_sha256"):
        raise ReattestError("checkpoint and assembled manifest converter identities differ")
    converter_hash = hashlib.sha256(json.dumps(
        inventory["converter_identity"], sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    if converter_hash != converter_identity:
        raise ReattestError("fresh inventory converter/bootstrap identity differs from pinned ARM64 identity")
    current = set()
    for closure in inventory.get("root_closures", []):
        for row in closure.get("package_identities", []):
            current.add((row["source"], row["name"], row["version"], row["architecture"], row["sha256"]))
    manifest_rows = {identity(row): row for row in manifest.get("packages", [])}
    if len(manifest_rows) != manifest.get("package_count"):
        raise ReattestError("assembled manifest has duplicate identities or an invalid count")
    checkpoint_rows = checkpoint.get("packages", {})
    if not isinstance(checkpoint_rows, dict):
        raise ReattestError("checkpoint packages must be an identity-keyed object")
    retained, rejected, checkpoint_identities = {}, [], set()
    for key, row in sorted(checkpoint_rows.items()):
        item = (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])
        canonical_key = "/".join(item[:4])
        if key != canonical_key:
            raise ReattestError(f"checkpoint key is not canonical for its signed identity: {key}")
        if item in checkpoint_identities:
            raise ReattestError(f"checkpoint repeats a source-qualified identity: {key}")
        checkpoint_identities.add(item)
        signed_row = manifest_rows.get(item)
        if signed_row is None:
            raise ReattestError(f"checkpoint identity is absent from signed assembled manifest: {key}")
        if item not in current:
            rejected.append({"key": key, "reason": "not-in-current-verified-index"})
            continue
        if row.get("converter_sha256") != inventory["converter_identity"]:
            raise ReattestError(f"checkpoint converter mismatch: {key}")
        cache = cache_root / row["source"] / row["rpm_filename"]
        signed = signed_root / row["source"] / signed_row["rpm_filename"]
        if (cache.is_symlink() or not cache.is_file()
                or sha256(cache) != row.get("rpm_sha256_unsigned")):
            raise ReattestError(f"verified unsigned cache hash mismatch: {key}")
        if (signed.is_symlink() or not signed.is_file()
                or sha256(signed) != signed_row.get("rpm_sha256_signed")
                or signed.stat().st_size != signed_row.get("rpm_size_signed")):
            raise ReattestError(f"verified signed RPM hash/size mismatch: {key}")
        updated = dict(row)
        updated["snapshot_id"] = inventory["source_snapshots"][row["source"]]
        retained[key] = updated
    current_signed = set(manifest_rows) & current
    current_checkpoint = checkpoint_identities & current
    if current_checkpoint != current_signed:
        missing = sorted(current_signed - current_checkpoint)[:5]
        raise ReattestError(f"current signed identities missing from checkpoint: {missing!r}")
    result = {"schema": 1, "arch": "aarch64", "source_registry": inventory["source_registry"],
              "plan_sha256": "", "converter_sha256": inventory["converter_identity"],
              "source_snapshots": inventory["source_snapshots"], "packages": retained,
              "batches": {}, "generation": int(checkpoint.get("generation", 0)) + 1}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return {"retained_exact_verified": len(retained), "stale_or_unreachable": rejected,
            "checkpoint_rows": len(checkpoint_rows), "assembled_manifest_rows": len(manifest_rows),
            "source_snapshots": inventory["source_snapshots"], "converter_identity_sha256": converter_hash}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("checkpoint", "inventory", "manifest", "cache-root", "signed-root", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--converter-identity", required=True)
    args = parser.parse_args()
    try:
        report = reattest(args.checkpoint, args.inventory, args.manifest,
                          args.cache_root, args.signed_root,
                          args.converter_identity, args.output)
    except (OSError, KeyError, ValueError, json.JSONDecodeError, ReattestError) as error:
        print(f"reattest-arm64-assembled-checkpoint: {error}", file=__import__("sys").stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
