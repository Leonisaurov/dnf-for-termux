#!/usr/bin/env python3
"""Verify and assemble an exact ARM64 catalog resume bundle from Actions artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile


class BundleError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def identity(row: dict) -> tuple[str, str, str, str, str]:
    return (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def check_sums(root: Path) -> None:
    sums = root / "SHA256SUMS"
    if not sums.is_file():
        raise BundleError(f"missing checksum file: {sums}")
    for line in sums.read_text().splitlines():
        if not line.strip():
            continue
        expected, name = line.split("  ", 1)
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise BundleError(f"unsafe checksum path: {name}")
        path = root.joinpath(*relative.parts)
        if path.is_symlink() or not path.is_file() or sha256(path) != expected:
            raise BundleError(f"artifact internal checksum mismatch: {name}")


def key_fingerprints(key: Path) -> list[str]:
    result = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(key)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise BundleError(f"cannot inspect public key {key}: {result.stderr.strip()}")
    return [line.split(":")[9] for line in result.stdout.splitlines()
            if line.startswith("fpr:") and len(line.split(":")) > 9]


def verify_gpg(key: Path, expected_fingerprint: str, data: Path, signature: Path) -> None:
    if key_fingerprints(key) != [expected_fingerprint]:
        raise BundleError(f"public key fingerprint differs from pin: {key}")
    with tempfile.TemporaryDirectory(prefix="dnf-arm64-bundle-gpg-") as tmp:
        env = dict(os.environ, GNUPGHOME=str(Path(tmp) / "gnupg"))
        Path(env["GNUPGHOME"]).mkdir(mode=0o700)
        for command in (["gpg", "--batch", "--import", str(key)],
                        ["gpg", "--batch", "--verify", str(signature), str(data)]):
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            if result.returncode:
                raise BundleError("detached signature verification failed: " + result.stderr.strip())


def checked_package_path(root: Path, row: dict, digest_field: str, size_field: str | None = None) -> Path:
    source, filename = row["source"], row["rpm_filename"]
    if PurePosixPath(source).name != source or not source.startswith("termux-"):
        raise BundleError(f"unsafe source directory in manifest: {source}")
    if PurePosixPath(filename).name != filename or filename in {"", ".", ".."}:
        raise BundleError(f"unsafe RPM filename in manifest: {filename}")
    path = root / source / filename
    if path.is_symlink() or not path.is_file() or sha256(path) != row.get(digest_field):
        raise BundleError(f"RPM bytes differ from signed manifest: {source}/{filename}")
    if size_field and path.stat().st_size != row.get(size_field):
        raise BundleError(f"RPM size differs from signed manifest: {source}/{filename}")
    return path


def validate_manifest(manifest: dict, count: int, arch: str, converter: str,
                      signer: str | None = None) -> dict[tuple, dict]:
    rows = manifest.get("packages", [])
    if manifest.get("arch") != arch or manifest.get("artifact_state") != "rpms-signed-and-hashed":
        raise BundleError("manifest architecture or finalized signing state differs")
    if manifest.get("package_count") != count or len(rows) != count:
        raise BundleError(f"manifest count differs: {len(rows)} != {count}")
    # Final source manifests carry converter identity per package. Checkpoint
    # and catalog-state documents carry the same identity at top level.
    manifest_converter = manifest.get("converter_sha256")
    if manifest_converter is not None and canonical_hash(manifest_converter) != converter:
        raise BundleError("manifest converter identity differs from its pin")
    found = {}
    for row in rows:
        key = identity(row)
        if key in found:
            raise BundleError(f"duplicate manifest identity: {key}")
        if canonical_hash(row.get("converter_sha256")) != converter:
            raise BundleError(f"converter identity differs from its pin for {key}")
        if manifest_converter is not None and row.get("converter_sha256") != manifest_converter:
            raise BundleError(f"converter identity differs for {key}")
        if signer and row.get("rpm_signer_fingerprint") != signer:
            raise BundleError(f"RPM signer differs for {key}")
        if (row.get("rpm_size_signed", 0) <= 0 or len(row.get("rpm_sha256_signed", "")) != 64
                or len(row.get("deb_sha256", "")) != 64):
            raise BundleError(f"invalid signed package hash or size: {key}")
        found[key] = row
    return found


def rpm_verify(path: Path, dbpath: Path) -> None:
    result = subprocess.run(["rpm", "--dbpath", str(dbpath), "-K", str(path)],
                            capture_output=True, text=True, check=False)
    output = result.stdout + result.stderr
    if result.returncode or "digests signatures OK" not in output:
        raise BundleError(f"RPM signature failed: {path.name}: {output.strip()}")


def audit_bootstrap_directories(rpms: list[Path], roster_path: Path) -> list[dict]:
    try:
        import rpm
    except ImportError as error:
        raise BundleError("python3-rpm is required for the bootstrap-directory header audit") from error
    roster = {line.strip() for line in roster_path.read_text().splitlines()
              if line.strip() and not line.lstrip().startswith("#")}
    if len(roster) != 531:
        raise BundleError(f"pinned ARM directory roster count differs: {len(roster)} != 531")
    violations = []
    claims = 0
    for path in rpms:
        fd = os.open(path, os.O_RDONLY)
        try:
            transaction = rpm.TransactionSet()
            # RPM signatures were verified against the two pinned public keys
            # immediately before this metadata-only pass. Avoid a second,
            # keyless signature check while reading header file/mode arrays.
            transaction.setVSFlags(rpm._RPMVSF_NOSIGNATURES | rpm._RPMVSF_NODIGESTS)
            header = transaction.hdrFromFdno(fd)
        except rpm.error as error:
            raise BundleError(f"cannot inspect RPM header {path.name}: {error}") from error
        finally:
            os.close(fd)
        paths = header[rpm.RPMTAG_FILENAMES]
        modes = header[rpm.RPMTAG_FILEMODES]
        if len(paths) != len(modes):
            raise BundleError(f"RPM file path/mode arrays differ: {path.name}")
        nevra = f"{header[rpm.RPMTAG_NAME]}-{header[rpm.RPMTAG_VERSION]}-{header[rpm.RPMTAG_RELEASE]}.{header[rpm.RPMTAG_ARCH]}"
        for package_path, mode in zip(paths, modes):
            if str(package_path) in roster and stat.S_ISDIR(int(mode)):
                claims += 1
                violations.append({"rpm": nevra, "path": str(package_path), "mode_octal": format(int(mode), "o")})
    return violations


def merge_checkpoint_rows(checkpoint: dict, rows: dict[tuple, dict], converter: str,
                          total_count: int) -> None:
    checkpoint_rows = checkpoint.get("packages", {})
    for key, row in rows.items():
        package_key = "/".join(key[:4])
        existing = checkpoint_rows.get(package_key)
        if existing is None:
            checkpoint_rows[package_key] = row
            continue
        if (identity(existing) != key
                or existing.get("rpm_sha256_unsigned") != row.get("rpm_sha256_unsigned")
                or canonical_hash(existing.get("converter_sha256")) != converter):
            raise BundleError(f"checkpoint row conflicts with verified tranche identity: {package_key}")
    if len(checkpoint_rows) != total_count:
        raise BundleError(f"merged checkpoint count differs: {len(checkpoint_rows)} != {total_count}")
    checkpoint["packages"] = checkpoint_rows


def assemble(args: argparse.Namespace) -> dict:
    prior = args.prior_root.resolve()
    state = args.state_root.resolve()
    if (prior / "output/global-out/source-manifest-signed.json").is_file() is False:
        raise BundleError("pinned prior artifact lacks finalized source manifest")
    check_sums(prior)
    check_sums(state)
    prior_manifest_path = prior / "output/global-out/source-manifest-signed.json"
    prior_signature = prior / "output/global-out/source-manifest-signed.json.asc"
    old_key = prior / "continuation-public.gpg"
    current_key = state / "continuation-public.gpg"
    previous_in_state = state / "previous-manifest.json"
    if previous_in_state.read_bytes() != prior_manifest_path.read_bytes():
        raise BundleError("state artifact prior manifest differs from the pinned 470 package artifact")
    if (state / "previous-manifest.json.asc").read_bytes() != prior_signature.read_bytes():
        raise BundleError("state artifact prior manifest signature differs from the pinned prior artifact")
    if key_fingerprints(old_key) != [args.old_fingerprint]:
        raise BundleError("prior fixture public key differs from signer pin")
    if key_fingerprints(current_key) != [args.new_fingerprint]:
        raise BundleError("current fixture public key differs from signer pin")

    prior_manifest = json.loads(prior_manifest_path.read_text())
    old_rows = validate_manifest(prior_manifest, args.prior_count, "aarch64", args.converter_identity)
    verify_gpg(old_key, args.old_fingerprint, prior_manifest_path, prior_signature)

    catalog_path = state / "catalog-state.json"
    catalog_sig = state / "catalog-state.json.asc"
    artifact_index = state.parent / "artifact-index.json"
    artifact_index_sig = state.parent / "artifact-index.json.asc"
    verify_gpg(current_key, args.new_fingerprint, catalog_path, catalog_sig)
    verify_gpg(current_key, args.new_fingerprint, artifact_index, artifact_index_sig)
    catalog = json.loads(catalog_path.read_text())
    current_manifest_path = state / "source-manifest-signed.json"
    current_manifest_sig = state / "source-manifest-signed.json.asc"
    current_manifest = json.loads(current_manifest_path.read_text())
    if current_manifest.get("package_count") != args.delta_manifest_count:
        raise BundleError(
            "signed delta manifest count differs from expected re-signed delta count: "
            f"declared={current_manifest.get('package_count')} "
            f"rows={len(current_manifest.get('packages', []))} expected={args.delta_manifest_count}"
        )
    verify_gpg(current_key, args.new_fingerprint, current_manifest_path, current_manifest_sig)
    delta_rows = validate_manifest(current_manifest, args.delta_manifest_count, "aarch64",
                                   args.converter_identity, args.new_fingerprint)

    if catalog.get("arch") != "aarch64" or canonical_hash(catalog.get("converter_sha256")) != args.converter_identity:
        raise BundleError("catalog state architecture or converter pin differs")
    if catalog.get("prior_manifest_package_count") != args.prior_count:
        raise BundleError("catalog state prior count differs")
    if catalog.get("retained_prior_count") != args.prior_count or catalog.get("stale_prior_rows"):
        raise BundleError("catalog state does not retain the exact prior package set")
    state_rows = catalog.get("packages", [])
    state_by_id = {identity(row): row for row in state_rows}
    if len(state_by_id) != args.total_count or len(state_rows) != args.total_count:
        raise BundleError("catalog state contains duplicate or missing package identities")
    if not set(old_rows).issubset(state_by_id):
        raise BundleError("catalog state omits a prior package identity")

    index = json.loads(artifact_index.read_text())
    if index.get("arch") != "aarch64" or str(index.get("run_id")) != str(args.run_id):
        raise BundleError("signed tranche artifact index has wrong architecture or run")
    tranche_specs = {"job-0001": (args.job1_cache, args.job1_signed),
                     "job-0002": (args.job2_cache, args.job2_signed),
                     "job-0003": (args.job3_cache, args.job3_signed)}
    artifact_rows = {
        job_id: {row["role"]: row for row in index.get("artifacts", [])
                 if row.get("job_id") == job_id}
        for job_id in tranche_specs
    }
    if set(artifact_rows) != set(tranche_specs):
        raise BundleError("artifact index does not contain exactly the three expected job pairs")

    new_cache_rows = {}
    signed_paths = {}
    unsigned_paths = {}
    for job, (cache_root_arg, signed_root_arg) in tranche_specs.items():
        cache_root, signed_root = cache_root_arg.resolve(), signed_root_arg.resolve()
        check_sums(cache_root)
        check_sums(signed_root)
        cache_manifest = json.loads((cache_root / "tranche-manifest.json").read_text())
        signed_manifest = json.loads((signed_root / "tranche-manifest.json").read_text())
        if (cache_manifest.get("job_id") != job or cache_manifest.get("kind") != "cache"
                or signed_manifest.get("job_id") != job or signed_manifest.get("kind") != "signed"):
            raise BundleError(f"tranche kind/job mismatch for {job}")
        pin_cache, pin_signed = artifact_rows[job].get("cache"), artifact_rows[job].get("signed")
        for manifest, pin in ((cache_manifest, pin_cache), (signed_manifest, pin_signed)):
            sums_path = (cache_root if manifest is cache_manifest else signed_root) / "SHA256SUMS"
            if (not pin or pin.get("package_count") != manifest.get("package_count")
                    or pin.get("manifest_sha256") != sha256((cache_root if manifest is cache_manifest else signed_root) / "tranche-manifest.json")):
                raise BundleError(f"tranche index manifest hash/count mismatch for {job}")
            if pin.get("sha256sums_sha256") != sha256(sums_path):
                raise BundleError(f"tranche index checksum-list hash mismatch for {job}")
            indexed_packages = {
                (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"]): row
                for row in pin.get("packages", [])
            }
            if set(indexed_packages) != {identity(row) for row in manifest.get("packages", [])}:
                raise BundleError(f"tranche index package set differs from manifest for {job}")
        cache_rows = {identity(row): row for row in cache_manifest.get("packages", [])}
        signed_rows = {identity(row): row for row in signed_manifest.get("packages", [])}
        if len(cache_rows) != len(cache_manifest.get("packages", [])) or set(cache_rows) != set(signed_rows):
            raise BundleError(f"cache/signed tranche identity mismatch for {job}")
        for key, row in cache_rows.items():
            if key in old_rows or key in new_cache_rows:
                raise BundleError(f"duplicate identity across prior/new tranche artifacts: {key}")
            signed_row = signed_rows[key]
            if row.get("rpm_sha256_signed") != signed_row.get("rpm_sha256_signed"):
                raise BundleError(f"signed RPM digest differs between paired tranche manifests: {key}")
            unsigned = checked_package_path(cache_root, row, "rpm_sha256_unsigned", "rpm_size_unsigned")
            signed = checked_package_path(signed_root, signed_row, "rpm_sha256_signed", "rpm_size_signed")
            if canonical_hash(row.get("converter_sha256")) != args.converter_identity:
                raise BundleError(f"tranche converter identity differs for {key}")
            new_cache_rows[key] = row
            unsigned_paths[key] = unsigned
            signed_paths[key] = signed
    if len(new_cache_rows) != args.new_count or len(old_rows) + len(new_cache_rows) != args.total_count:
        raise BundleError("old/new package counts do not add to the pinned full catalog")
    if set(old_rows) & set(new_cache_rows):
        raise BundleError("new tranche repeats an exact prior package identity")
    rehashed_prior = set(old_rows) & set(delta_rows)
    delta_new = set(delta_rows) - set(old_rows)
    if delta_new != set(new_cache_rows):
        raise BundleError("signed delta identities do not match the exact new tranche identities")
    if set(state_by_id) != (set(old_rows) | set(new_cache_rows)):
        raise BundleError("catalog state identity set differs from exact prior plus new tranche union")

    prior_rehashed_by_current_manifest = sum(
        delta_rows[key].get("rpm_sha256_signed") != old_rows[key].get("rpm_sha256_signed")
        for key in rehashed_prior
    )
    current_rows = {**old_rows, **{key: delta_rows[key] for key in delta_new}}
    for key, row in current_rows.items():
        state_row = state_by_id[key]
        if key in old_rows:
            if state_row.get("rpm_sha256_signed") != old_rows[key].get("rpm_sha256_signed"):
                raise BundleError(f"catalog state prior RPM hash differs from its pinned prior archive: {key}")
            if state_row.get("rpm_signer_fingerprint") != args.old_fingerprint:
                raise BundleError(f"catalog state prior RPM signer differs from its pinned key: {key}")
            # State references preserve the original prior artifact bytes. The
            # newer union manifest may record a re-signed copy that was not
            # exported; verify the artifact reference against the old manifest.
            rpm = checked_package_path(prior / "output/global-out", old_rows[key],
                                       "rpm_sha256_signed", "rpm_size_signed")
            cache_row = json.loads((prior / "reattested-checkpoint.json").read_text())["packages"].get(
                "/".join((row["source"], row["name"], row["version"], row["architecture"])))
            if not cache_row:
                raise BundleError(f"prior checkpoint row missing: {key}")
            cache = checked_package_path(prior / "output/rpm-cache", cache_row, "rpm_sha256_unsigned")
            if state_row.get("artifact_ref", {}).get("role") != "prior-archive":
                raise BundleError(f"prior state artifact reference differs: {key}")
        else:
            if (state_row.get("rpm_sha256_signed") != row.get("rpm_sha256_signed")
                    or state_row.get("rpm_signer_fingerprint") != args.new_fingerprint):
                raise BundleError(f"catalog state new RPM digest/signer differs: {key}")
            rpm, cache = signed_paths[key], unsigned_paths[key]
            ref = state_row.get("artifact_ref", {})
            job_id = new_cache_rows[key].get("job_id")
            job_pins = artifact_rows.get(job_id, {})
            required_names = {job_pins.get("cache", {}).get("name"), job_pins.get("signed", {}).get("name")}
            if (ref.get("role") != "new-tranche" or str(ref.get("run_id")) != str(args.run_id)
                    or not required_names.issubset(set(ref.get("artifact_names", [])))):
                raise BundleError(f"new state artifact reference differs: {key}")
        state_cache_hash = state_row.get("rpm_sha256_unsigned")
        if state_cache_hash and sha256(cache) != state_cache_hash:
            raise BundleError(f"catalog-state unsigned cache hash differs: {key}")
        if key not in signed_paths:
            signed_paths[key] = rpm
        if key not in unsigned_paths:
            unsigned_paths[key] = cache

    dbpath = args.rpm_dbpath.resolve()
    dbpath.mkdir(parents=True, exist_ok=True)
    for command in (["rpm", "--dbpath", str(dbpath), "--initdb"],
                    ["rpm", "--dbpath", str(dbpath), "--import", str(old_key)],
                    ["rpm", "--dbpath", str(dbpath), "--import", str(current_key)]):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise BundleError("cannot initialize isolated RPM signature database: " + result.stderr.strip())

    output = args.output_root.resolve()
    if output.exists() and any(output.iterdir()):
        raise BundleError(f"output directory is not empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    cache_root = output / "rpm-cache"
    signed_root = output / "global-out"
    cache_root.mkdir(); signed_root.mkdir()
    verified_rpms = []
    for key, row in current_rows.items():
        signed_source = signed_paths[key]
        unsigned_source = unsigned_paths[key]
        rpm_verify(signed_source, dbpath)
        source = row["source"]
        for source_path, dest_root in ((signed_source, signed_root), (unsigned_source, cache_root)):
            destination = dest_root / source / row["rpm_filename"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise BundleError(f"duplicate staged output path: {destination}")
            shutil.copyfile(source_path, destination)
        verified_rpms.append(signed_root / source / row["rpm_filename"])

    # Verify the current source-specific repository metadata carried by the signed state.
    # Do not copy it into the consumer view: it may describe re-signed copies of
    # prior packages that were intentionally not exported in the signed tranche.
    metadata_hashes = catalog.get("repo_metadata_sha256", {})
    metadata_root = state / "repo-metadata"
    provenance_root = output / "provenance"
    provenance_root.mkdir()
    original_metadata_root = provenance_root / "original-repomd"
    for relative, expected in metadata_hashes.items():
        relative_path = PurePosixPath(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise BundleError(f"unsafe repository metadata path: {relative}")
        source_path = metadata_root.joinpath(*relative_path.parts)
        if source_path.is_symlink() or not source_path.is_file() or sha256(source_path) != expected:
            raise BundleError(f"repository metadata hash differs: {relative}")
        preserved = original_metadata_root / relative_path
        preserved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, preserved)
    for source in sorted({row["source"] for row in current_rows.values()}):
        repomd = metadata_root / source / "repodata/repomd.xml"
        signature = metadata_root / source / "repodata/repomd.xml.asc"
        if repomd.exists() or signature.exists():
            if not repomd.is_file() or not signature.is_file():
                raise BundleError(f"incomplete signed repodata for {source}")
            verify_gpg(current_key, args.new_fingerprint, repomd, signature)

    shutil.copyfile(prior_manifest_path, provenance_root / "prior-source-manifest-signed.json")
    shutil.copyfile(prior_signature, provenance_root / "prior-source-manifest-signed.json.asc")
    shutil.copyfile(current_manifest_path, provenance_root / "delta-source-manifest-signed.json")
    shutil.copyfile(current_manifest_sig, provenance_root / "delta-source-manifest-signed.json.asc")
    shutil.copyfile(current_key, output / "continuation-public.gpg")

    checkpoint_path = state / "continuation-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text())
    if checkpoint.get("arch") != "aarch64" or checkpoint.get("source_registry") != catalog.get("source_registry"):
        raise BundleError("state checkpoint architecture or source registry differs")
    merge_checkpoint_rows(checkpoint, new_cache_rows, args.converter_identity, args.total_count)
    checkpoint["source_snapshots"] = catalog.get("current_source_snapshots", checkpoint.get("source_snapshots"))
    checkpoint["converter_sha256"] = catalog["converter_sha256"]
    (output / "continuation-checkpoint.json").write_text(json.dumps(checkpoint, indent=2, sort_keys=True) + "\n")

    assembled_packages = []
    for key, row in current_rows.items():
        assembled_packages.append({**row, "artifact_ref": state_by_id[key].get("artifact_ref", {})})
    assembled_manifest = {
        "schema": 1, "arch": "aarch64", "artifact_state": "verified-rpms-exact-union",
        "source_registry": catalog["source_registry"],
        "converter_sha256": catalog["converter_sha256"],
        "package_count": len(assembled_packages),
        "packages": sorted(assembled_packages, key=lambda row: (
            row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])),
    }
    assembled_manifest_path = output / "assembled-source-manifest.json"
    assembled_manifest_path.write_text(json.dumps(assembled_manifest, indent=2, sort_keys=True) + "\n")

    violations = audit_bootstrap_directories(verified_rpms, args.directory_roster.resolve())
    report = {"schema": 1, "arch": "aarch64", "prior_records": len(old_rows),
              "new_records": len(new_cache_rows), "total_records": len(current_rows),
              "signed_delta_manifest_records": len(delta_rows),
              "prior_records_rehashed_in_delta_manifest": len(rehashed_prior),
              "duplicate_records": 0, "converter_identity_sha256": args.converter_identity,
              "prior_signer_fingerprint": args.old_fingerprint,
              "new_signer_fingerprint": args.new_fingerprint,
              "verified_rpm_signatures": len(verified_rpms),
              "prior_records_rehashed_in_current_manifest": prior_rehashed_by_current_manifest,
              "verified_signed_repodata_sources": len({PurePosixPath(path).parts[0] for path in metadata_hashes}),
              "original_repodata_copied_to_consumer_view": False,
              "bootstrap_directory_claim_violations": violations,
              "source_counts": {source: sum(row["source"] == source for row in current_rows.values())
                                for source in sorted({row["source"] for row in current_rows.values()})}}
    (output / "resume-artifact-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior-root", type=Path, required=True)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--job1-cache", type=Path, required=True)
    parser.add_argument("--job1-signed", type=Path, required=True)
    parser.add_argument("--job2-cache", type=Path, required=True)
    parser.add_argument("--job2-signed", type=Path, required=True)
    parser.add_argument("--job3-cache", type=Path, required=True)
    parser.add_argument("--job3-signed", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--rpm-dbpath", type=Path, required=True)
    parser.add_argument("--directory-roster", type=Path, required=True)
    parser.add_argument("--converter-identity", required=True)
    parser.add_argument("--old-fingerprint", required=True)
    parser.add_argument("--new-fingerprint", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--prior-count", type=int, default=470)
    parser.add_argument("--new-count", type=int, default=234)
    parser.add_argument("--delta-manifest-count", type=int, default=329)
    parser.add_argument("--total-count", type=int, default=704)
    args = parser.parse_args()
    try:
        print(json.dumps(assemble(args), sort_keys=True))
    except (BundleError, OSError, KeyError, ValueError, json.JSONDecodeError) as error:
        print(f"verify-arm64-resume-artifacts: {error}", file=__import__("sys").stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
