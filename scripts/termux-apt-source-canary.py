#!/usr/bin/env python3
"""Convert a tiny, explicitly selected set from signed optional Termux APT sources.

This non-publishing qualification entry point verifies each source's InRelease
and Packages digest, then resolves dependency closure under source/ABI policy
before using the existing DEB-to-RPM converter.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/termux-apt-sources.json"
DEFAULT_PLAN = ROOT / "config/termux-source-canary.json"
APT = importlib.machinery.SourceFileLoader(
    "termux_apt_converter", str(ROOT / "scripts/termux-apt-to-rpm.py")
).load_module()


class CanaryError(RuntimeError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise CanaryError(f"refusing non-HTTPS source URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "dnf-for-termux-source-canary/1"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CanaryError(f"download failed for {url}: {error}") from error


def verified_release(source_id: str, source: dict, arch: str,
                     config_dir: Path, signed_payload: bytes | None = None) -> dict:
    if arch not in source["architectures"]:
        raise CanaryError(f"{source_id}: architecture {arch} is not declared")
    key = config_dir / source["key_file"]
    if not key.is_file():
        raise CanaryError(f"{source_id}: pinned public key is missing: {key}")
    base = source["base_url"].rstrip("/")
    release_url = f"{base}/dists/{source['distribution']}/InRelease"
    signed = signed_payload if signed_payload is not None else fetch(release_url)
    with tempfile.TemporaryDirectory(prefix="dnf-termux-source-gpg-") as temp:
        home = Path(temp) / "gnupg"
        home.mkdir(mode=0o700)
        env = dict(os.environ, GNUPGHOME=str(home))
        imported = subprocess.run(
            ["gpg", "--batch", "--quiet", "--import", str(key)],
            env=env, text=True, capture_output=True, check=False,
        )
        if imported.returncode:
            raise CanaryError(f"{source_id}: cannot import pinned source key: {imported.stderr}")
        listed = subprocess.run(
            ["gpg", "--batch", "--with-colons", "--list-keys"],
            env=env, text=True, capture_output=True, check=False,
        )
        primary_keys: list[str] = []
        pending_primary = False
        for line in listed.stdout.splitlines():
            fields = line.split(":")
            if fields[0] == "pub":
                pending_primary = True
            elif fields[0] == "fpr" and pending_primary:
                primary_keys.append(fields[9])
                pending_primary = False
        if primary_keys != [source["key_fingerprint"]]:
            raise CanaryError(
                f"{source_id}: key file primary fingerprints {primary_keys!r} do not equal the pin"
            )
        signed_path = Path(temp) / "InRelease"
        release_path = Path(temp) / "Release"
        signed_path.write_bytes(signed)
        result = subprocess.run(
            ["gpg", "--batch", "--status-fd", "1", "--output", str(release_path),
             "--decrypt", str(signed_path)],
            env=env, text=True, capture_output=True, check=False,
        )
        valid = [line.split()[2] for line in result.stdout.splitlines()
                 if line.startswith("[GNUPG:] VALIDSIG ")]
        if result.returncode or valid != [source["key_fingerprint"]]:
            raise CanaryError(
                f"{source_id}: InRelease signer {valid!r} does not equal pinned fingerprint"
            )
        release_text = release_path.read_text(encoding="utf-8", errors="strict")
    fields: dict[str, str] = {}
    hashes: dict[str, tuple[str, int]] = {}
    in_sha256 = False
    for line in release_text.splitlines():
        if line and not line[0].isspace() and ":" in line:
            name, value = line.split(":", 1)
            in_sha256 = name == "SHA256"
            if name in {"Suite", "Codename", "Origin", "Label", "Date", "Architectures", "Components"}:
                fields[name] = value.strip()
            continue
        if in_sha256 and line.strip():
            parts = line.split()
            if len(parts) == 3:
                hashes[parts[2]] = (parts[0], int(parts[1]))
    if arch not in fields.get("Architectures", "").split():
        raise CanaryError(f"{source_id}: signed Release excludes architecture {arch}")
    if source["component"] not in fields.get("Components", "").split():
        raise CanaryError(f"{source_id}: signed Release excludes component {source['component']}")
    relative = f"{source['component']}/binary-{arch}/Packages"
    if relative not in hashes:
        raise CanaryError(f"{source_id}: signed InRelease has no SHA256 for {relative}")
    return {
        "inrelease_url": release_url,
        "inrelease_sha256": sha256_bytes(signed),
        "release_fields": fields,
        "index_relative_path": relative,
        "index_sha256": hashes[relative][0],
        "index_size": hashes[relative][1],
        "key_fingerprint": valid[0],
    }


def source_packages(source_id: str, source: dict, arch: str,
                    config_dir: Path, snapshot_dir: Path | None = None,
                    require_existing_snapshot: bool = False) -> tuple[list[dict], dict]:
    # Repositories can publish a new signed InRelease and Packages object while
    # these two HTTP requests are in flight. Retry the complete authenticated
    # pair a small number of times; every accepted index still has to match the
    # digest and size from its own pinned-key-verified InRelease.
    cached_release = cached_index = None
    release_path = index_path = None
    if snapshot_dir is not None:
        source_snapshot = snapshot_dir / source_id
        release_path, index_path = source_snapshot / "InRelease", source_snapshot / "Packages"
        if require_existing_snapshot and not source_snapshot.is_dir():
            raise CanaryError(f"{source_id}: pinned signed source snapshot directory is missing")
        if release_path.is_symlink() or index_path.is_symlink():
            raise CanaryError(f"{source_id}: source snapshot files must not be symlinks")
        release_exists, index_exists = release_path.is_file(), index_path.is_file()
        if require_existing_snapshot and not (release_exists and index_exists):
            raise CanaryError(f"{source_id}: pinned signed InRelease/Packages files are missing")
        if release_exists != index_exists:
            raise CanaryError(f"{source_id}: incomplete signed source snapshot on disk")
        if release_exists:
            cached_release, cached_index = release_path.read_bytes(), index_path.read_bytes()

    mismatch = False
    attempts = 1 if cached_release is not None else 3
    for _attempt in range(attempts):
        signed_release = cached_release if cached_release is not None else fetch(
            f"{source['base_url'].rstrip('/')}/dists/{source['distribution']}/InRelease")
        verified = verified_release(source_id, source, arch, config_dir, signed_payload=signed_release)
        index_url = (
            f"{source['base_url'].rstrip('/')}/dists/{source['distribution']}/"
            f"{verified['index_relative_path']}"
        )
        index = cached_index if cached_index is not None else fetch(index_url)
        if len(index) == verified["index_size"] and sha256_bytes(index) == verified["index_sha256"]:
            if snapshot_dir is not None and cached_release is None:
                source_snapshot = snapshot_dir / source_id
                source_snapshot.mkdir(parents=True, exist_ok=True)
                temporary_release = release_path.with_name("InRelease.tmp")
                temporary_index = index_path.with_name("Packages.tmp")
                temporary_release.write_bytes(signed_release)
                temporary_index.write_bytes(index)
                temporary_release.replace(release_path)
                temporary_index.replace(index_path)
            break
        mismatch = True
        if cached_release is not None:
            break
    else:
        if mismatch:
            raise CanaryError(
                f"{source_id}: Packages does not match signed InRelease after 3 fresh pairs"
            )
        raise CanaryError(f"{source_id}: cannot obtain signed Packages index")
    if mismatch and cached_release is not None:
        raise CanaryError(f"{source_id}: pinned Packages does not match pinned signed InRelease")
    try:
        records = APT.parse_deb822(index.decode("utf-8", errors="strict"))
    except (UnicodeError, APT.ConversionError) as error:
        raise CanaryError(f"{source_id}: malformed signed Packages index: {error}") from error
    packages = []
    for record in records:
        name = record.get("Package", "")
        package_arch = record.get("Architecture", "")
        if not name or package_arch not in {arch, "all"}:
            continue
        filename = record.get("Filename", "")
        if (not filename.startswith("pool/") or "\\" in filename
                or posixpath.normpath(filename) != filename
                or any(part in {"", ".", ".."} for part in filename.split("/"))):
            raise CanaryError(f"{source_id}: unsafe package path for {name}")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", record.get("SHA256", "")):
            raise CanaryError(f"{source_id}: missing SHA256 for {name}")
        record["_repo_base"] = source["base_url"].rstrip("/")
        record["_source_id"] = source_id
        record["_source_abi"] = source["abi"]
        record["_source_priority"] = source["priority"]
        packages.append(record)
    if not packages:
        raise CanaryError(f"{source_id}: signed index contains no {arch}/all packages")
    verified.update({"index_url": index_url, "index_sha256": sha256_bytes(index), "packages": len(packages)})
    return packages, verified


def latest_package(packages: list[dict], package_name: str, arch: str) -> dict:
    candidates = [package for package in packages if package["Package"] == package_name]
    if not candidates:
        raise CanaryError(f"package {package_name!r} is absent from its signed source")
    selected = candidates[0]
    for candidate in candidates[1:]:
        if APT.debian_version_matches(candidate["Version"], ">>", selected["Version"]):
            selected = candidate
        elif APT.debian_version_matches(candidate["Version"], "=", selected["Version"]):
            if candidate["Architecture"] == arch and selected["Architecture"] == "all":
                selected = candidate
            elif candidate["Architecture"] == selected["Architecture"] and candidate["SHA256"] != selected["SHA256"]:
                raise CanaryError(f"ambiguous same-version copies of {package_name}")
    return selected


def allowed_dependency(source: dict, candidate: dict, package_name: str) -> bool:
    """Whether an indexed package may satisfy a dependency from this source."""
    source_id = candidate.get("_source_id", "")
    if source_id not in source.get("allowed_dependencies", []):
        return False
    if candidate.get("_source_abi") == source.get("abi"):
        return True
    return (
        source.get("cross_abi_policy") == "allowlist"
        and package_name in source.get("cross_abi_allowlist", [])
        and source.get("abi") == "glibc"
        and candidate.get("_source_abi") == "bionic"
    )


def choose_dependency(source: dict, package_name: str, candidates: list[dict],
                      operator: str = "", required_version: str = "") -> dict:
    eligible = [candidate for candidate in candidates
                if candidate["Package"] == package_name
                and allowed_dependency(source, candidate, package_name)
                and APT.debian_version_matches(candidate["Version"], operator, required_version)]
    if not eligible:
        raise CanaryError(f"no dependency candidate for {package_name} within ABI/source policy")
    top_priority = max(candidate["_source_priority"] for candidate in eligible)
    top = [candidate for candidate in eligible if candidate["_source_priority"] == top_priority]
    identities = {(candidate["Version"], candidate["SHA256"]) for candidate in top}
    if len(identities) != 1:
        raise CanaryError(f"equal-priority version/checksum conflict for {package_name}")
    return top[0]


def _provider_matches(package: dict, name: str, operator: str, version: str) -> bool:
    """Check a package name or Debian Provides entry without relaxing versions."""
    if package["Package"] == name:
        return APT.debian_version_matches(package["Version"], operator, version)
    for item in APT.split_relation(package.get("Provides", ""), ","):
        atom = APT.parse_atom(item)
        if not atom or atom[0] != name:
            continue
        _, provided_operator, provided_version = atom
        if operator and (provided_operator != "=" or not provided_version):
            continue
        if operator and not APT.debian_version_matches(provided_version, operator, version):
            continue
        return True
    return False


def _choose_atom(source: dict, atom: tuple[str, str, str], candidates: list[dict],
                 arch: str) -> dict:
    name, operator, version = atom
    eligible = [candidate for candidate in candidates
                if allowed_dependency(source, candidate, name)
                and _provider_matches(candidate, name, operator, version)]
    if not eligible:
        raise CanaryError(f"no dependency candidate for {name} within ABI/source policy")
    priority = max(item["_source_priority"] for item in eligible)
    preferred = [item for item in eligible if item["_source_priority"] == priority]
    native = [item for item in preferred if item.get("Architecture") == arch]
    if native:
        preferred = native
    top = preferred[0]
    for item in preferred[1:]:
        if APT.debian_version_matches(item["Version"], ">>", top["Version"]):
            top = item
        elif APT.debian_version_matches(item["Version"], "=", top["Version"]):
            if item["SHA256"] != top["SHA256"] or item["_source_id"] != top["_source_id"]:
                raise CanaryError(f"equal-priority version/checksum conflict for {name}")
    return top


def resolve_dependency_closure(seed_source: str, seed: dict,
                               indexes: dict[str, list[dict]], sources: dict,
                               arch: str) -> list[tuple[str, dict]]:
    """Resolve one seed and its dependency closure, preserving source and ABI rules."""
    pool = [package for records in indexes.values() for package in records]
    selected: dict[tuple[str, str, str], tuple[str, dict]] = {}
    pending = [(seed_source, seed)]
    while pending:
        source_id, package = pending.pop(0)
        identity = (source_id, package["Package"], package["Version"])
        if identity in selected:
            continue
        selected[identity] = (source_id, package)
        source = sources[source_id]
        for field in ("Pre-Depends", "Depends"):
            for group in APT.split_relation(package.get(field, ""), ","):
                choices = []
                errors = []
                for alternative in APT.split_relation(group, "|"):
                    if not APT.relation_applies(alternative, arch):
                        continue
                    atom = APT.parse_atom(alternative)
                    if atom is None:
                        errors.append(alternative)
                    else:
                        choices.append(atom)
                if errors:
                    raise CanaryError(f"cannot parse {field} of {package['Package']}: "
                                      + "; ".join(errors))
                if not choices:
                    # Every alternative was excluded by a Debian architecture restriction.
                    continue
                resolved = None
                for atom in choices:
                    try:
                        resolved = _choose_atom(source, atom, pool, arch)
                        break
                    except CanaryError as error:
                        if "no dependency candidate" not in str(error):
                            raise
                if resolved is None:
                    raise CanaryError(f"cannot resolve {field} of {package['Package']}: {group}")
                pending.append((resolved["_source_id"], resolved))
    return list(selected.values())


def validate_selection_consistency(selected: list[tuple[str, dict]], sources: dict) -> None:
    """Reject a bounded selection that cannot represent one installable package identity."""
    by_name: dict[str, list[tuple[str, dict]]] = {}
    for source_id, package in selected:
        by_name.setdefault(package["Package"], []).append((source_id, package))
    for name, records in by_name.items():
        rpms = {(APT.rpm_version(package["Version"]), package.get("Architecture", ""))
                for _, package in records}
        if len(rpms) > 1:
            raise CanaryError(f"incompatible selected versions or architectures for {name}")
        abis = {sources[source_id]["abi"] for source_id, _ in records}
        if len(abis) > 1:
            raise CanaryError(f"selected package {name} crosses ABI boundaries")
        identities = {(source_id, package["SHA256"]) for source_id, package in records}
        if len(identities) > 1:
            raise CanaryError(f"ambiguous selected source/checksum identity for {name}")


def finalize_signed_manifest(output: Path) -> dict:
    """Record post-rpmsign bytes and verify every staged RPM against that manifest."""
    output = output.resolve()
    manifest_path = output / "source-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    packages = manifest.get("packages")
    if not isinstance(packages, list) or not packages:
        raise CanaryError("source manifest has no packages")
    for record in packages:
        source = record.get("source", "")
        filename = record.get("rpm_filename", "")
        if (not re.fullmatch(r"[a-z0-9-]+", source) or not filename
                or Path(filename).name != filename or "\\" in filename
                or not filename.endswith(".rpm")):
            raise CanaryError("source manifest contains an unsafe RPM path")
        rpm_path = output / source / filename
        if rpm_path.is_symlink() or not rpm_path.is_file():
            raise CanaryError(f"staged RPM is missing or not a regular file: {source}/{filename}")
        resolved = rpm_path.resolve()
        try:
            resolved.relative_to(output)
        except ValueError as error:
            raise CanaryError(f"staged RPM escapes output directory: {source}/{filename}") from error
        if "rpm_sha256_unsigned" not in record:
            record["rpm_sha256_unsigned"] = record.pop("rpm_sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", record["rpm_sha256_unsigned"]):
            raise CanaryError(f"manifest lacks pre-sign RPM checksum: {source}/{filename}")
        record["rpm_sha256_signed"] = APT.sha256(resolved)
    manifest["artifact_state"] = "rpms-signed-and-hashed"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
    verify_signed_manifest(output)
    return manifest


def verify_signed_manifest(output: Path) -> dict:
    output = output.resolve()
    manifest = json.loads((output / "source-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("artifact_state") != "rpms-signed-and-hashed":
        raise CanaryError("source manifest is not finalized after RPM signing")
    packages = manifest.get("packages", [])
    if (not isinstance(packages, list) or not packages
            or manifest.get("package_count") != len(packages)):
        raise CanaryError("final source manifest package count does not match its rows")
    seen_paths = set()
    for record in packages:
        source = record.get("source", "")
        filename = record.get("rpm_filename", "")
        if (not re.fullmatch(r"[a-z0-9-]+", source) or not filename
                or Path(filename).name != filename or "\\" in filename
                or not filename.endswith(".rpm")):
            raise CanaryError("source manifest contains an unsafe RPM path")
        if (source, filename) in seen_paths:
            raise CanaryError(f"source manifest repeats RPM path: {source}/{filename}")
        seen_paths.add((source, filename))
        rpm_path = output / source / filename
        if rpm_path.is_symlink() or not rpm_path.is_file():
            raise CanaryError(f"staged RPM is missing or not a regular file: {source}/{filename}")
        expected = record.get("rpm_sha256_signed", "")
        if not re.fullmatch(r"[0-9a-f]{64}", expected) or APT.sha256(rpm_path) != expected:
            raise CanaryError(f"final signed RPM checksum mismatch: {source}/{filename}")
    return manifest


def source_conflicts(indexes: dict[str, list[dict]], sources: dict) -> list[dict]:
    by_name: dict[str, list[tuple[str, dict]]] = {}
    for sid, records in indexes.items():
        for package in records:
            by_name.setdefault(package["Package"], []).append((sid, package))
    conflicts = []
    for name, records in sorted(by_name.items()):
        source_ids = {sid for sid, _ in records}
        if len(records) < 2:
            continue
        ordered = sorted(records, key=lambda pair: (-sources[pair[0]]["priority"], pair[0]))
        conflicts.append({
            "name": name,
            "cross_source": len(source_ids) > 1,
            "candidates": [{"source": sid, "abi": sources[sid]["abi"],
                            "priority": sources[sid]["priority"],
                            "version": package["Version"], "sha256": package["SHA256"]}
                           for sid, package in ordered],
            "preferred_within_abi": {
                abi: next(sid for sid, _ in ordered if sources[sid]["abi"] == abi)
                for abi in dict.fromkeys(sources[sid]["abi"] for sid, _ in ordered)
            },
        })
    return conflicts


def run_canary(config_path: Path, plan_path: Path, arch: str,
               work: Path, output: Path) -> dict:
    config_path = config_path.resolve()
    plan_path = plan_path.resolve()
    work = work.resolve()
    output = output.resolve()
    config = json.loads(config_path.read_text())
    plan = json.loads(plan_path.read_text())
    sources = config["sources"]
    requested = plan["packages"]
    bootstrap_roots = plan.get("bootstrap_roots", {})
    if not isinstance(bootstrap_roots, dict):
        raise CanaryError("bootstrap_roots must map source IDs to package-name arrays")
    if set(bootstrap_roots) - {"termux-main"}:
        raise CanaryError("bootstrap_roots may only name packages from termux-main")
    for source_id, names in bootstrap_roots.items():
        if (not isinstance(names, list) or not names
                or any(not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", name)
                       for name in names)):
            raise CanaryError(f"{source_id}: bootstrap_roots must contain valid package names")
    if plan.get("arch") and plan["arch"] != arch:
        raise CanaryError(f"plan architecture {plan['arch']} does not match requested {arch}")
    # Refuse unsupported bootstrap targets before fetching or converting packages.
    APT.bootstrap_owned_directories(arch)
    source_ids = list(dict.fromkeys([
        *plan.get("inventory_sources", []), *requested.keys(), *bootstrap_roots.keys()
    ]))
    if not source_ids:
        raise CanaryError("canary plan has no sources")
    # Load every source permitted to satisfy an edge from a requested source.
    # Otherwise absence from the partial index set could silently change resolution.
    pending_sources = list(source_ids)
    while pending_sources:
        sid = pending_sources.pop()
        if sid not in sources:
            raise CanaryError(f"unknown source ID: {sid}")
        for dependency_source in sources[sid].get("allowed_dependencies", []):
            if dependency_source not in source_ids:
                source_ids.append(dependency_source)
                pending_sources.append(dependency_source)
    if "termux-main" not in source_ids:
        raise CanaryError("termux-main must be inventoried for priority/conflict comparison")
    if set(source_ids) - set(sources):
        raise CanaryError(f"unknown source IDs: {sorted(set(source_ids)-set(sources))}")
    indexes: dict[str, list[dict]] = {}
    verifications: dict[str, dict] = {}
    for sid in source_ids:
        indexes[sid], verifications[sid] = source_packages(
            sid, sources[sid], arch, config_path.parent
        )

    selected: list[tuple[str, dict]] = []
    for sid, names in requested.items():
        if sid == "termux-main":
            raise CanaryError("this canary slice intentionally converts optional sources only")
        for name in names:
            package = latest_package(indexes[sid], name, arch)
            selected.extend(resolve_dependency_closure(sid, package, indexes, sources, arch))
    for sid, names in bootstrap_roots.items():
        for name in names:
            package = latest_package(indexes[sid], name, arch)
            selected.extend(resolve_dependency_closure(sid, package, indexes, sources, arch))

    unique_selected = {}
    for source_id, package in selected:
        unique_selected[(source_id, package["Package"], package["Version"],
                         package.get("Architecture", ""), package.get("SHA256", ""))] = (
                             source_id, package
                         )
    selected = list(unique_selected.values())
    validate_selection_consistency(selected, sources)
    max_packages = plan.get("max_packages", 32)
    max_deb_bytes = plan.get("max_deb_bytes", 10 * 1024 * 1024)
    if (not isinstance(max_packages, int) or isinstance(max_packages, bool) or max_packages < 1
            or not isinstance(max_deb_bytes, int) or isinstance(max_deb_bytes, bool)
            or max_deb_bytes < 1):
        raise CanaryError("plan package and byte limits must be positive integers")
    if len(selected) > max_packages:
        raise CanaryError(f"dependency closure has {len(selected)} packages; limit is {max_packages}")
    sizes = []
    for _, package in selected:
        try:
            size = int(package["Size"])
        except (KeyError, TypeError, ValueError) as error:
            raise CanaryError("selected signed package has an invalid Size") from error
        if size <= 0:
            raise CanaryError(f"selected signed package has a non-positive Size: {package['Package']}")
        sizes.append(size)
    total_deb_bytes = sum(sizes)
    if total_deb_bytes > max_deb_bytes:
        raise CanaryError(
            f"dependency closure is {total_deb_bytes} bytes; limit is {max_deb_bytes}"
        )

    conflicts = source_conflicts(indexes, sources)

    output.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": 1,
        "arch": arch,
        "source_registry": config.get("source_registry", ""),
        "verified_sources": verifications,
        "source_name_conflicts": conflicts,
        "package_count": len(selected),
        "deb_download_bytes": total_deb_bytes,
        "packages": [],
    }
    for source_id, package in selected:
        source = sources[source_id]
        package_work = work / "convert" / source_id
        deb_path = package_work / "debs" / Path(package["Filename"]).name
        deb_path.parent.mkdir(parents=True, exist_ok=True)
        data = fetch(f"{source['base_url'].rstrip('/')}/{package['Filename']}")
        digest = sha256_bytes(data)
        if digest != package["SHA256"]:
            raise CanaryError(f"{source_id}/{package['Package']}: DEB SHA256 mismatch")
        deb_path.write_bytes(data)
        source_output = output / source_id
        source_output.mkdir(parents=True, exist_ok=True)
        rpm_path = APT.write_rpm(package, deb_path, source_output, package_work, arch)
        rpm_digest = APT.sha256(rpm_path)
        manifest["packages"].append({
            "source": source_id,
            "abi": source["abi"],
            "priority": source["priority"],
            "trust": source["trust"],
            "name": package["Package"],
            "version": package["Version"],
            "architecture": package["Architecture"],
            "deb_sha256": digest,
            "rpm_sha256_unsigned": rpm_digest,
            "rpm_filename": rpm_path.name,
            "dependencies": [
                {"name": dependency["Package"], "version": dependency["Version"],
                 "source": dependency_source}
                for dependency_source, dependency in resolve_dependency_closure(
                    source_id, package, indexes, sources, arch
                ) if (dependency_source, dependency["Package"], dependency["Version"])
                   != (source_id, package["Package"], package["Version"])
            ],
        })
    (output / "source-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), default="aarch64")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--finalize-signed-manifest", action="store_true",
                        help="hash the staged RPMs after rpm --addsign and verify manifest hashes")
    args = parser.parse_args()
    try:
        if args.finalize_signed_manifest:
            report = finalize_signed_manifest(args.out)
            print(f"verified final signed RPM bytes for {len(report['packages'])} manifest rows")
            return 0
        if args.work is None:
            parser.error("--work is required unless --finalize-signed-manifest is used")
        report = run_canary(args.config, args.plan, args.arch, args.work, args.out)
    except (CanaryError, APT.ConversionError, KeyError, OSError,
            json.JSONDecodeError, subprocess.SubprocessError) as error:
        print(f"source-canary: {error}", file=sys.stderr)
        return 1
    print(f"converted {len(report['packages'])} selected source packages into separate repos; "
          f"selected {report['deb_download_bytes']} signed DEB bytes")
    print(f"verified {len(report['verified_sources'])} signed source indexes; "
          f"observed {len(report['source_name_conflicts'])} duplicate-name groups")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
