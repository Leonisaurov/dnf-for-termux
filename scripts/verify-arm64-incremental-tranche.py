#!/usr/bin/env python3
"""Verify an uploaded ARM64 tranche without rerunning its conversions."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


class TrancheVerifyError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def key_fingerprint(key: Path) -> str:
    result = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(key)],
                            capture_output=True, text=True, check=False)
    fingerprints = [line.split(":")[9] for line in result.stdout.splitlines()
                    if line.startswith("fpr:") and len(line.split(":")) > 9]
    if result.returncode or len(fingerprints) != 1:
        raise TrancheVerifyError(f"expected one public-key fingerprint in {key.name}")
    return fingerprints[0]


def identity(row: dict) -> tuple:
    return (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])


def verify_prior_union(prior_manifest: dict, full_manifest: dict, tranche_rows: dict,
                       prior_package_count: int) -> dict:
    """Prove that a tranche's claimed full catalog is exactly prior ∪ tranche."""
    prior_rows_list = prior_manifest.get("packages", [])
    prior_rows = {identity(row): row for row in prior_rows_list}
    full_rows = {identity(row): row for row in full_manifest.get("packages", [])}
    if (prior_manifest.get("arch") != "aarch64"
            or prior_manifest.get("artifact_state") not in ("rpms-signed-and-hashed", "verified-rpms-exact-union")
            or len(prior_rows) != len(prior_rows_list)
            or len(prior_rows) != prior_package_count
            or prior_manifest.get("package_count") != prior_package_count):
        raise TrancheVerifyError("prior manifest architecture, state, count, or identities are invalid")
    prior_ids, tranche_ids, full_ids = set(prior_rows), set(tranche_rows), set(full_rows)
    if prior_ids & tranche_ids:
        raise TrancheVerifyError("tranche repeats an exact prior identity")
    if full_ids != prior_ids | tranche_ids:
        raise TrancheVerifyError("full manifest is not the exact prior plus tranche identity union")
    if full_manifest.get("package_count") != len(full_rows):
        raise TrancheVerifyError("full manifest package count differs from its unique identities")
    for key, prior in prior_rows.items():
        full = full_rows[key]
        for field in ("rpm_filename", "rpm_sha256_signed", "rpm_size_signed", "rpm_signer_fingerprint"):
            if prior.get(field) != full.get(field):
                raise TrancheVerifyError(f"full manifest changes prior {field}: {key}")
    return {"prior_records": len(prior_rows), "tranche_records": len(tranche_ids),
            "union_records": len(full_rows)}


def check_sums(root: Path) -> None:
    sums = root / "SHA256SUMS"
    if not sums.is_file():
        raise TrancheVerifyError(f"missing tranche checksums: {sums}")
    for line in sums.read_text().splitlines():
        digest, rel = line.split(maxsplit=1)
        path = root / rel.lstrip(" *")
        if path.is_symlink() or not path.is_file() or sha256(path) != digest:
            raise TrancheVerifyError(f"tranche file checksum mismatch: {rel}")


def verify(root: Path, output: Path, run_id: str, expected_count: int | None = None,
           prior_manifest_path: Path | None = None) -> dict:
    root = root.resolve()
    cache_root, signed_root = root / "job-0001-cache", root / "job-0001-signed"
    check_sums(cache_root); check_sums(signed_root)
    cache_manifest = json.loads((cache_root / "tranche-manifest.json").read_text())
    signed_manifest = json.loads((signed_root / "tranche-manifest.json").read_text())
    plan = json.loads((root / "new-tranche-plan.json").read_text())
    state = json.loads((root / "state.json").read_text())
    full_manifest_path = root / "source-manifest-signed.json"
    full_signature = root / "source-manifest-signed.json.asc"
    full_key = root / "metadata-fixture-public.gpg"
    package_key = root / "new-package-public.gpg"
    full_manifest = json.loads(full_manifest_path.read_text())
    metadata_report = json.loads((root / "advance-repodata-report.json").read_text())
    if cache_manifest.get("job_id") != "job-0001" or cache_manifest.get("kind") != "cache":
        raise TrancheVerifyError("cache manifest job/kind mismatch")
    if signed_manifest.get("job_id") != "job-0001" or signed_manifest.get("kind") != "signed":
        raise TrancheVerifyError("signed manifest job/kind mismatch")
    cache_rows = {identity(row): row for row in cache_manifest.get("packages", [])}
    signed_rows = {identity(row): row for row in signed_manifest.get("packages", [])}
    planned_rows = {identity(row): row for row in plan.get("new_packages", [])}
    if not (len(cache_rows) == len(signed_rows) == len(planned_rows)
            == cache_manifest.get("package_count") == signed_manifest.get("package_count")
            == plan.get("new_package_count")):
        raise TrancheVerifyError("planned/cache/signed tranche identity counts differ")
    if set(cache_rows) != set(signed_rows) or set(signed_rows) != set(planned_rows):
        raise TrancheVerifyError("planned/cache/signed tranche exact identities differ")
    full_rows = {identity(row): row for row in full_manifest.get("packages", [])}
    if (full_manifest.get("artifact_state") != "verified-rpms-exact-union"
            or len(full_rows) != full_manifest.get("package_count")):
        raise TrancheVerifyError("detached-signed full manifest has invalid state/count/identity set")
    state_rows = {identity(row) for row in state.get("new_packages", [])}
    if (int(state.get("prior_package_count", -1)) + len(signed_rows) != len(full_rows)
            or state_rows != set(signed_rows)):
        raise TrancheVerifyError("full signed manifest does not equal the exact prior plus tranche union")
    union_report = None
    if prior_manifest_path is not None:
        prior_manifest = json.loads(prior_manifest_path.read_text())
        union_report = verify_prior_union(prior_manifest, full_manifest, signed_rows,
                                          int(state.get("prior_package_count", -1)))
    for key, row in signed_rows.items():
        full = full_rows.get(key)
        if full is None or any(full.get(field) != row.get(field) for field in (
                "rpm_filename", "rpm_sha256_signed", "rpm_size_signed", "rpm_signer_fingerprint")):
            raise TrancheVerifyError(f"signed tranche row differs from full manifest: {key}")
    if expected_count is not None and len(signed_rows) != expected_count:
        raise TrancheVerifyError(f"tranche count differs from fixture: {len(signed_rows)} != {expected_count}")
    package_fpr = key_fingerprint(package_key)
    for key, row in signed_rows.items():
        cache_row, plan_row = cache_rows[key], planned_rows[key]
        for field in ("rpm_filename",):
            if row.get(field) != plan_row.get(field):
                raise TrancheVerifyError(f"signed row differs from plan field {field}: {key}")
        if (not isinstance(row.get("rpm_sha256_signed"), str) or len(row["rpm_sha256_signed"]) != 64
                or not isinstance(row.get("rpm_size_signed"), int) or row["rpm_size_signed"] <= 0):
            raise TrancheVerifyError(f"signed RPM digest or size is missing: {key}")
        if row.get("rpm_signer_fingerprint") != package_fpr:
            raise TrancheVerifyError(f"RPM signer differs from retained package key: {key}")
        signed_path = signed_root / row["source"] / row["rpm_filename"]
        cache_path = cache_root / cache_row["source"] / cache_row["rpm_filename"]
        if sha256(signed_path) != row.get("rpm_sha256_signed") or signed_path.stat().st_size != row.get("rpm_size_signed"):
            raise TrancheVerifyError(f"signed RPM hash/size differs: {key}")
        if (sha256(cache_path) != cache_row.get("rpm_sha256_unsigned")
                or cache_row.get("rpm_sha256_unsigned") != plan_row.get("rpm_sha256_unsigned")):
            raise TrancheVerifyError(f"unsigned cache hash differs: {key}")
    metadata_fpr = key_fingerprint(full_key)
    if metadata_report.get("metadata_signer_fingerprint") != metadata_fpr:
        raise TrancheVerifyError("metadata report signer differs from retained public key")
    with tempfile.TemporaryDirectory(prefix="arm64-tranche-gpg-") as temp:
        home = Path(temp) / "gnupg"; home.mkdir(mode=0o700)
        env = dict(__import__("os").environ, GNUPGHOME=str(home))
        for command in (["gpg", "--batch", "--import", str(full_key)],
                        ["gpg", "--batch", "--verify", str(full_signature), str(full_manifest_path)]):
            checked = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            if checked.returncode:
                raise TrancheVerifyError("assembled manifest signature failed: " + checked.stderr.strip())
    dbpath = output.resolve().parent / (output.stem + "-rpmdb")
    dbpath.mkdir(parents=True, exist_ok=True)
    subprocess.run(["rpm", "--dbpath", str(dbpath), "--initdb"], check=True,
                   capture_output=True, text=True)
    subprocess.run(["rpm", "--dbpath", str(dbpath), "--import", str(package_key)], check=True,
                   capture_output=True, text=True)
    for row in signed_rows.values():
        path = signed_root / row["source"] / row["rpm_filename"]
        result = subprocess.run(["rpm", "--dbpath", str(dbpath), "-K", str(path)],
                                capture_output=True, text=True, check=False)
        text = result.stdout + result.stderr
        if result.returncode or "signatures OK" not in text:
            raise TrancheVerifyError(f"RPM signature verification failed: {path.name}: {text.strip()}")
    validations = metadata_report.get("rebuilt_repodata_validation", [])
    for source in validations:
        if source.get("primary_status") != "ok" or source.get("mismatches"):
            raise TrancheVerifyError(f"rebuilt metadata is not exact for {source.get('source')}")
        for entry in source.get("repomd_data", []):
            if entry.get("actual_sha256") != entry.get("expected_sha256") or entry.get("actual_size") != entry.get("expected_size"):
                raise TrancheVerifyError(f"repomd metadata digest/size mismatch: {source.get('source')}/{entry.get('type')}")
    report = {"schema": 1, "run_id": str(run_id), "new_distinct_signed_rpms": len(signed_rows),
              "by_source": {source: sum(row["source"] == source for row in signed_rows.values())
                            for source in sorted({row["source"] for row in signed_rows.values()})},
              "package_signer_fingerprint": package_fpr, "metadata_signer_fingerprint": metadata_fpr,
              "repodata_sources_verified": len(validations),
              "repodata_packages_indexed": sum(int(source["package_count"]) for source in validations),
              "artifact_state_package_count": state.get("new_package_count")}
    if union_report is not None:
        report["exact_prior_union"] = union_report
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--expected-count", type=int)
    parser.add_argument("--prior-manifest", type=Path,
                        help="independently verified prior manifest whose exact union the tranche claims")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.root, args.output, args.run_id, args.expected_count,
                                args.prior_manifest), sort_keys=True))
    except (OSError, KeyError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError,
            TrancheVerifyError) as error:
        print(f"verify-arm64-incremental-tranche: {error}", file=__import__("sys").stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
