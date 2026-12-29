#!/usr/bin/env python3
"""Re-attest prior unsigned RPM cache rows against a new signed APT snapshot."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile

import importlib.machinery

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = importlib.machinery.SourceFileLoader(
    "resume_apt_source_pipeline", str(ROOT / "scripts/resume-apt-source-pipeline.py")
).load_module()


class ReattestError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_key(source: str, name: str, version: str, architecture: str) -> str:
    return "/".join((source, name, version, architecture))


def checked_child(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if relative.is_absolute() or len(relative.parts) != 1 or relative.name in {"", ".", ".."}:
        raise ReattestError(f"unsafe artifact filename: {name}")
    path = root / relative.name
    if path.is_symlink() or not path.is_file():
        raise ReattestError(f"artifact file is missing or unsafe: {path}")
    return path


def verify_manifest_signature(manifest: Path, signature: Path, public_key: Path,
                              expected_fingerprint: str) -> None:
    result = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(public_key)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise ReattestError("cannot inspect prior fixture public key")
    fingerprints = [line.split(":")[9] for line in result.stdout.splitlines()
                    if line.startswith("fpr:") and len(line.split(":")) > 9]
    if fingerprints != [expected_fingerprint]:
        raise ReattestError(f"prior manifest key differs from pin: {fingerprints}")
    with tempfile.TemporaryDirectory(prefix="dnf-reattest-gpg-") as directory:
        home = Path(directory) / "gnupg"
        home.mkdir(mode=0o700)
        env = dict(os.environ, GNUPGHOME=str(home))
        for command in (["gpg", "--batch", "--import", str(public_key)],
                        ["gpg", "--batch", "--verify", str(signature), str(manifest)]):
            verified = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            if verified.returncode:
                raise ReattestError("prior source manifest signature verification failed: "
                                    + verified.stderr.strip())


def validate_final_manifest(manifest: dict, expected_package_count: int | None = None,
                            expected_signer_fingerprint: str | None = None) -> list[dict]:
    packages = manifest.get("packages", [])
    if manifest.get("artifact_state") != "rpms-signed-and-hashed":
        raise ReattestError("prior artifact manifest is not finalized after signing")
    if manifest.get("package_count") != len(packages):
        raise ReattestError("prior manifest package count mismatch")
    if expected_package_count is not None and len(packages) != expected_package_count:
        raise ReattestError(
            f"prior manifest package count differs from fixture pin: {len(packages)} != {expected_package_count}"
        )
    seen = set()
    for row in packages:
        identity = (row["source"], row["name"], row["version"],
                    row["architecture"], row["deb_sha256"])
        if identity in seen:
            raise ReattestError(f"duplicate prior manifest package identity: {identity}")
        seen.add(identity)
        if (not isinstance(row.get("rpm_size_signed"), int) or row["rpm_size_signed"] <= 0
                or not isinstance(row.get("rpm_sha256_signed"), str)
                or len(row["rpm_sha256_signed"]) != 64
                or any(char not in "0123456789abcdef" for char in row["rpm_sha256_signed"])):
            raise ReattestError(f"prior signed RPM digest or size is invalid: {identity}")
        if (expected_signer_fingerprint is not None
                and row.get("rpm_signer_fingerprint") != expected_signer_fingerprint):
            raise ReattestError(f"prior RPM signer differs from exact fixture key: {identity}")
    return packages


def reattest(args: argparse.Namespace) -> dict:
    manifest_path = args.manifest.resolve()
    manifest = json.loads(manifest_path.read_text())
    # The detached manifest is signed by a dedicated metadata key. Package
    # RPMs can legitimately retain more than one historical package signer.
    packages = validate_final_manifest(manifest, args.expected_package_count)
    allowed_rpm_fingerprints = set(args.rpm_fingerprint or ())
    if not allowed_rpm_fingerprints:
        allowed_rpm_fingerprints.add(args.manifest_signer_fingerprint)
    for row in packages:
        if row.get("rpm_signer_fingerprint") not in allowed_rpm_fingerprints:
            raise ReattestError(
                f"prior RPM signer is not in the explicit key set: "
                f"{row.get('rpm_signer_fingerprint')} for {row['source']}/{row['name']}"
            )
    checkpoint = json.loads(args.input_checkpoint.resolve().read_text())
    inventory = json.loads(args.inventory.resolve().read_text())
    if (manifest.get("arch") != args.arch or checkpoint.get("arch") != args.arch
            or inventory.get("arch") != args.arch):
        raise ReattestError("prior artifact, checkpoint, and current inventory architectures differ")
    if manifest.get("source_registry") != inventory.get("source_registry"):
        raise ReattestError("prior and current source registries differ")
    converter = inventory["converter_identity"]
    converter_hash = PIPELINE.canonical_hash(converter)
    if converter_hash != args.converter_identity_sha256:
        raise ReattestError("current converter/bootstrap identity differs from expected pin")
    old_schedule = json.loads(args.schedule.resolve().read_text())
    if (old_schedule.get("arch") != args.arch
            or old_schedule.get("converter_identity_sha256") != converter_hash
            or PIPELINE.canonical_hash(old_schedule.get("converter_identity")) != converter_hash
            or sha256(args.schedule.resolve()) != args.schedule_sha256):
        raise ReattestError("prior immutable schedule does not match its provenance pins")
    verify_manifest_signature(manifest_path, Path(args.signature).resolve(),
                              Path(args.public_key).resolve(), args.manifest_signer_fingerprint)

    current = set()
    for closure in inventory.get("root_closures", []):
        for row in closure.get("package_identities", []):
            current.add((row["source"], row["name"], row["version"],
                         row["architecture"], row["sha256"]))

    dbpath = Path(args.rpm_dbpath).resolve()
    dbpath.mkdir(parents=True, exist_ok=True)
    for command in [["rpm", "--dbpath", str(dbpath), "--initdb"]] + [
        ["rpm", "--dbpath", str(dbpath), "--import", str(Path(key).resolve())]
        for key in (args.rpm_public_key or [args.public_key])
    ]:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise ReattestError("cannot initialize isolated prior RPM verifier: " + result.stderr.strip())

    prior_packages = checkpoint.get("packages", {})
    retained = {}
    rejected = []
    seen = set()
    for row in packages:
        source, name, version = row["source"], row["name"], row["version"]
        architecture, deb_sha = row["architecture"], row["deb_sha256"]
        identity = (source, name, version, architecture, deb_sha)
        if identity in seen:
            raise ReattestError(f"duplicate prior manifest package identity: {source}/{name}/{version}")
        seen.add(identity)
        key = package_key(source, name, version, architecture)
        saved = prior_packages.get(key)
        if not saved or saved.get("deb_sha256") != deb_sha or saved.get("converter_sha256") != converter:
            raise ReattestError(f"prior checkpoint row differs from signed manifest: {key}")
        if row.get("converter_sha256") != converter:
            raise ReattestError(f"prior manifest converter differs from current converter: {key}")
        source_output = Path(args.output_root).resolve() / source
        source_cache = Path(args.cache_root).resolve() / source
        signed = checked_child(source_output, row["rpm_filename"])
        unsigned = checked_child(source_cache, saved["rpm_filename"])
        if sha256(signed) != row.get("rpm_sha256_signed"):
            raise ReattestError(f"prior signed RPM digest mismatch: {key}")
        if signed.stat().st_size != row.get("rpm_size_signed"):
            raise ReattestError(f"prior signed RPM size mismatch: {key}")
        if sha256(unsigned) != row.get("rpm_sha256_unsigned") or sha256(unsigned) != saved.get("rpm_sha256_unsigned"):
            raise ReattestError(f"prior unsigned cache digest mismatch: {key}")
        verification = subprocess.run(["rpm", "--dbpath", str(dbpath), "-K", str(signed)],
                                      capture_output=True, text=True, check=False)
        if verification.returncode or "signatures OK" not in (verification.stdout + verification.stderr):
            raise ReattestError(f"prior signed RPM verification failed: {key}: "
                                + (verification.stdout + verification.stderr).strip())
        if identity not in current:
            rejected.append({"identity": list(identity), "reason": "identity-not-in-current-signed-inventory"})
            continue
        updated = dict(saved)
        updated["snapshot_id"] = inventory["source_snapshots"][source]
        retained[key] = updated

    output = {"schema": 1, "arch": args.arch, "source_registry": inventory["source_registry"],
              "plan_sha256": "", "converter_sha256": converter,
              "source_snapshots": inventory["source_snapshots"],
              "packages": retained, "batches": {}, "generation": int(checkpoint.get("generation", 0)) + 1}
    target = Path(args.output_checkpoint).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
    retained_by_source = dict(sorted(Counter(row["source"] for row in retained.values()).items()))
    report = {"schema": 1, "arch": args.arch, "prior_manifest_count": len(packages),
              "verified_prior_reuse": len(retained), "verified_prior_reuse_by_source": retained_by_source,
              "rejected_prior_rows": rejected,
              "converter_identity_sha256": converter_hash,
              "source_snapshots": inventory["source_snapshots"]}
    Path(args.report).resolve().write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=("aarch64",), required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--rpm-public-key", type=Path, action="append",
                        help="additional exact package-signing public key; repeat for old/new signers")
    parser.add_argument("--rpm-fingerprint", action="append",
                        help="allowed package-signing fingerprint; repeat for retained signers")
    parser.add_argument("--manifest-signer-fingerprint", required=True)
    parser.add_argument("--expected-package-count", type=int,
                        help="optional fixture-specific package-count assertion")
    parser.add_argument("--schedule", type=Path, required=True)
    parser.add_argument("--schedule-sha256", required=True)
    parser.add_argument("--converter-identity-sha256", required=True)
    parser.add_argument("--input-checkpoint", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--output-checkpoint", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--rpm-dbpath", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = reattest(args)
    except (OSError, KeyError, ValueError, json.JSONDecodeError, ReattestError) as error:
        print(f"reattest-apt-source-checkpoint: {error}", file=sys.stderr)
        return 1
    print(json.dumps({key: value for key, value in report.items() if key != "source_snapshots"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
