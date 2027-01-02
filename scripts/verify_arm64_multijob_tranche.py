#!/usr/bin/env python3
"""Verify a signed ARM64 tranche exported from multiple conversion jobs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import os
import re
import sys


class VerifyError(RuntimeError):
    pass


def selected_job_ids(state: dict) -> list[str]:
    """Use the job IDs recorded by the scheduler in the tranche state."""
    selected = state.get("selected_jobs")
    if not isinstance(selected, list) or not selected:
        raise VerifyError("tranche state has no selected scheduler jobs")
    ids = [row.get("id") if isinstance(row, dict) else None for row in selected]
    if any(not isinstance(job_id, str) or not re.fullmatch(r"job-[0-9]{4}", job_id)
           for job_id in ids):
        raise VerifyError("tranche state contains an unsafe or malformed job ID")
    if len(ids) != len(set(ids)):
        raise VerifyError("tranche state contains duplicate selected job IDs")
    return ids


def verify_prior_union(prior: dict, full_rows: dict, signed_rows: dict,
                       state_prior_count: int) -> None:
    prior_rows = {identity(row): row for row in prior.get("packages", [])}
    if (prior.get("arch") != "aarch64"
            or prior.get("package_count") != len(prior_rows)
            or len(prior_rows) != state_prior_count):
        raise VerifyError("pinned prior manifest architecture/count differs from tranche state")
    if set(prior_rows) & set(signed_rows):
        raise VerifyError("new tranche repeats a source-qualified prior identity")
    if set(full_rows) != set(prior_rows) | set(signed_rows):
        raise VerifyError("full signed manifest is not the exact prior plus tranche union")
    for key, old in prior_rows.items():
        current = full_rows[key]
        for field in ("rpm_filename", "rpm_sha256_signed", "rpm_size_signed", "rpm_signer_fingerprint"):
            if old.get(field) != current.get(field):
                raise VerifyError(f"full manifest changes prior {field}: {key}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identity(row: dict) -> tuple:
    return row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"]


def expected_rpm_evr(debian_version: str) -> tuple[str, str, str]:
    """Mirror the converter's documented Debian-version to RPM-EVR mapping."""
    epoch, version = (debian_version.split(":", 1) if ":" in debian_version
                      else ("0", debian_version))
    if "-" in version:
        upstream, release = version.rsplit("-", 1)
    else:
        upstream, release = version, "0"
    return epoch, upstream.replace("-", "^"), release


def expected_rpm_architecture(debian_architecture: str) -> str:
    return "noarch" if debian_architecture == "all" else debian_architecture


def fingerprint(key: Path) -> str:
    result = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(key)],
                            capture_output=True, text=True, check=False)
    rows = [line.split(":") for line in result.stdout.splitlines() if line.startswith("fpr:")]
    if result.returncode or len(rows) != 1 or len(rows[0]) <= 9:
        raise VerifyError(f"expected one public-key fingerprint in {key.name}")
    return rows[0][9]


def check_sums(root: Path, name: str) -> None:
    sums = root / "SHA256SUMS"
    if not sums.is_file():
        raise VerifyError(f"missing checksums: {name}/SHA256SUMS")
    result = subprocess.run(["sha256sum", "--check", "SHA256SUMS"], cwd=root,
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise VerifyError(f"checksum failure in {name}: {result.stdout}{result.stderr}")


def verify(root: Path, output: Path, expected_count: int,
           prior_manifest_path: Path | None = None) -> dict:
    root = root.resolve()
    check_sums(root, "tranche")
    full_path = root / "source-manifest-signed.json"
    full_sig = root / "source-manifest-signed.json.asc"
    metadata_key = root / "metadata-fixture-public.gpg"
    package_key = root / "new-package-public.gpg"
    full = json.loads(full_path.read_text())
    state = json.loads((root / "state.json").read_text())
    plan = json.loads((root / "new-tranche-plan.json").read_text())
    repodata = json.loads((root / "advance-repodata-report.json").read_text())
    if full.get("arch") != "aarch64" or full.get("artifact_state") != "verified-rpms-exact-union":
        raise VerifyError("full manifest is not a verified aarch64 RPM union")
    full_rows = {identity(row): row for row in full.get("packages", [])}
    if len(full_rows) != full.get("package_count"):
        raise VerifyError("full signed manifest has duplicate rows or wrong count")

    package_fpr, metadata_fpr = fingerprint(package_key), fingerprint(metadata_key)
    if repodata.get("metadata_signer_fingerprint") != metadata_fpr:
        raise VerifyError("repodata metadata signer differs from retained public key")
    if len(state.get("new_packages", [])) != expected_count or len(plan.get("new_packages", [])) != expected_count:
        raise VerifyError("state or conversion plan count differs from expected tranche count")
    job_ids = selected_job_ids(state)
    if int(state.get("prior_package_count", -1)) + expected_count != len(full_rows):
        raise VerifyError("full manifest is not prior union plus this tranche")
    planned = {identity(row) for row in plan["new_packages"]}
    state_ids = {identity(row) for row in state["new_packages"]}
    if len(planned) != expected_count or planned != state_ids:
        raise VerifyError("plan/state identities differ or duplicate")
    assigned_jobs = {row.get("job_id") for row in state["new_packages"]}
    if assigned_jobs != set(job_ids):
        raise VerifyError("selected scheduler jobs differ from the jobs assigned to tranche rows")

    signed_rows = {}
    cache_rows = {}
    per_job = {}
    for job_id in job_ids:
        cache_root, signed_root = root / f"{job_id}-cache", root / f"{job_id}-signed"
        check_sums(cache_root, f"{job_id}-cache")
        check_sums(signed_root, f"{job_id}-signed")
        cache_manifest = json.loads((cache_root / "tranche-manifest.json").read_text())
        signed_manifest = json.loads((signed_root / "tranche-manifest.json").read_text())
        if cache_manifest.get("job_id") != job_id or cache_manifest.get("kind") != "cache":
            raise VerifyError(f"{job_id} cache manifest has wrong job/kind")
        if signed_manifest.get("job_id") != job_id or signed_manifest.get("kind") != "signed":
            raise VerifyError(f"{job_id} signed manifest has wrong job/kind")
        cache_by_id = {identity(row): row for row in cache_manifest.get("packages", [])}
        signed_by_id = {identity(row): row for row in signed_manifest.get("packages", [])}
        if (len(cache_by_id) != cache_manifest.get("package_count")
                or len(signed_by_id) != signed_manifest.get("package_count")
                or set(cache_by_id) != set(signed_by_id)):
            raise VerifyError(f"{job_id} cache/signed identities or counts differ")
        for key, signed in signed_by_id.items():
            if signed.get("job_id") != job_id:
                raise VerifyError(f"{job_id} manifest contains a row assigned to another job: {key}")
            if key in signed_rows:
                raise VerifyError(f"duplicate identity across tranche jobs: {key}")
            full_row = full_rows.get(key)
            if full_row is None:
                raise VerifyError(f"new identity absent from signed full manifest: {key}")
            for field in ("rpm_filename", "rpm_sha256_signed", "rpm_size_signed", "rpm_signer_fingerprint"):
                if signed.get(field) != full_row.get(field):
                    raise VerifyError(f"{job_id} signed row differs from full manifest field {field}: {key}")
            if signed.get("rpm_signer_fingerprint") != package_fpr:
                raise VerifyError(f"package signer mismatch: {key}")
            cache = cache_by_id[key]
            signed_path = signed_root / signed["source"] / signed["rpm_filename"]
            cache_path = cache_root / cache["source"] / cache["rpm_filename"]
            if (sha256(signed_path) != signed["rpm_sha256_signed"]
                    or signed_path.stat().st_size != signed["rpm_size_signed"]):
                raise VerifyError(f"signed RPM digest/size mismatch: {signed_path.name}")
            if sha256(cache_path) != cache.get("rpm_sha256_unsigned"):
                raise VerifyError(f"unsigned cache digest mismatch: {cache_path.name}")
            signed_rows[key] = signed
            cache_rows[key] = cache
        per_job[job_id] = len(signed_by_id)

    if set(signed_rows) != planned:
        raise VerifyError("three signed job manifests do not equal the exact conversion plan")

    prior_count = int(state["prior_package_count"])
    if prior_manifest_path is not None:
        prior = json.loads(prior_manifest_path.read_text())
        verify_prior_union(prior, full_rows, signed_rows, prior_count)

    with tempfile.TemporaryDirectory(prefix="arm64-multijob-rpmdb-") as temp:
        db = Path(temp) / "rpmdb"
        subprocess.run(["rpm", "--dbpath", str(db), "--initdb"], check=True, capture_output=True, text=True)
        subprocess.run(["rpm", "--dbpath", str(db), "--import", str(package_key)], check=True,
                       capture_output=True, text=True)
        for row in signed_rows.values():
            assigned_job = row.get("job_id")
            if assigned_job not in job_ids:
                raise VerifyError(f"signed row references an unselected job: {assigned_job}")
            path = root / f"{assigned_job}-signed" / row["source"] / row["rpm_filename"]
            result = subprocess.run(["rpm", "--dbpath", str(db), "-K", str(path)],
                                    capture_output=True, text=True, check=False)
            if result.returncode or "signatures OK" not in (result.stdout + result.stderr):
                raise VerifyError(f"RPM signature failed: {path.name}: {result.stdout}{result.stderr}")
            header = subprocess.run(["rpm", "--dbpath", str(db), "-qp", "--qf",
                                     "%{NAME}|%{EPOCHNUM}|%{VERSION}|%{RELEASE}|%{ARCH}|%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}.rpm",
                                     str(path)], capture_output=True, text=True, check=False)
            epoch, version, release = expected_rpm_evr(row["version"])
            expected_header = f"{row['name']}|{epoch}|{version}|{release}|{expected_rpm_architecture(row['architecture'])}|{row['rpm_filename']}"
            if header.returncode or header.stdout.rstrip("\n") != expected_header:
                raise VerifyError(
                    f"RPM header identity mismatch: {path.name}: rc={header.returncode} "
                    f"stdout={header.stdout!r} stderr={header.stderr!r} expected={expected_header!r}"
                )

    with tempfile.TemporaryDirectory(prefix="arm64-multijob-gpg-") as temp:
        home = Path(temp) / "gnupg"
        home.mkdir(mode=0o700)
        env = dict(os.environ, GNUPGHOME=str(home))
        for command in (["gpg", "--batch", "--import", str(metadata_key)],
                        ["gpg", "--batch", "--verify", str(full_sig), str(full_path)]):
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            if result.returncode:
                raise VerifyError("full manifest signature failed: " + result.stderr.strip())

    validations = repodata.get("rebuilt_repodata_validation", [])
    if not validations or any(row.get("primary_status") != "ok" or row.get("mismatches") for row in validations):
        raise VerifyError("rebuilt source metadata contains a mismatch")
    for row in validations:
        for data in row.get("repomd_data", []):
            if data.get("actual_sha256") != data.get("expected_sha256") or data.get("actual_size") != data.get("expected_size"):
                raise VerifyError(f"repodata digest/size mismatch: {row.get('source')}/{data.get('type')}")
    for rel, expected in state.get("repo_metadata_sha256", {}).items():
        path = root / "repo-metadata" / rel
        if not path.is_file() or sha256(path) != expected:
            raise VerifyError(f"exported repo metadata digest mismatch: {rel}")

    report = {
        "arch": "aarch64", "new_distinct_signed_rpms": len(signed_rows),
        "prior_manifest_records": prior_count,
        "full_manifest_records": len(full_rows), "by_job": per_job,
        "by_source": {source: sum(row["source"] == source for row in signed_rows.values())
                      for source in sorted({row["source"] for row in signed_rows.values()})},
        "package_signer_fingerprint": package_fpr,
        "metadata_signer_fingerprint": metadata_fpr,
        "repodata_sources_verified": len(validations),
        "rpm_signatures_verified": len(signed_rows),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--expected-count", required=True, type=int)
    parser.add_argument("--prior-manifest", type=Path,
                        help="verify the exact signed union against a pinned prior manifest")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.root, args.output, args.expected_count,
                                args.prior_manifest), sort_keys=True))
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError,
            subprocess.CalledProcessError, VerifyError) as error:
        print(f"verify-arm64-multijob-tranche: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
