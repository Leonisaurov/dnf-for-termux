#!/usr/bin/env python3
"""Plan exact RPM metadata registration for a verified Termux base package.

This command is read-only. It accepts registration only when the package is
the exact signed APT identity already installed by DPKG, every RPM payload path
matches the guest, DPKG lists the payload plus only real directory ancestors,
and no RPM owner or duplicate NEVRA exists. It emits a durable JSON plan; the
caller performs the separate RPM --justdb transaction only for status=eligible.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any


BASELINE_SCRIPT = Path(__file__).with_name("verify-rpm-runtime-baseline.py")
SPEC = importlib.util.spec_from_file_location("verify_rpm_runtime_baseline", BASELINE_SCRIPT)
if not SPEC or not SPEC.loader:
    raise RuntimeError("cannot load baseline path verifier")
BASELINE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = BASELINE
SPEC.loader.exec_module(BASELINE)
APT_SPEC = importlib.util.spec_from_file_location(
    "termux_apt_to_rpm", Path(__file__).with_name("termux-apt-to-rpm.py")
)
if not APT_SPEC or not APT_SPEC.loader:
    raise RuntimeError("cannot load canonical Termux Debian-to-RPM EVR mapping")
APT = importlib.util.module_from_spec(APT_SPEC)
sys.modules[APT_SPEC.name] = APT
APT_SPEC.loader.exec_module(APT)


def parse_nevra(label: str) -> dict[str, str]:
    try:
        name_epoch, version_arch = label.split(":", 1)
        name, epoch = name_epoch.rsplit("-", 1)
        version_release, arch = version_arch.rsplit(".", 1)
        version, release = version_release.rsplit("-", 1)
    except ValueError as error:
        raise ValueError(f"malformed RPM NEVRA: {label}") from error
    if not name or not re.fullmatch(r"[0-9]+", epoch) or not version or not release or not arch:
        raise ValueError(f"malformed RPM NEVRA: {label}")
    return {"name": name, "epoch": epoch, "version": version, "release": release, "arch": arch,
            "nevra": label}


def parse_record(text: str) -> dict[str, str] | None:
    if text.strip() == "absent":
        return None
    rows = [line.split("\t") for line in text.splitlines() if line]
    if len(rows) != 1 or len(rows[0]) != 4:
        raise ValueError("DPKG record must be one name/version/architecture/status row or 'absent'")
    name, version, arch, status = rows[0]
    return {"name": name, "version": version, "architecture": arch, "status": status}


def parse_owners(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        fields = line.split("\t", 2)
        if len(fields) != 3 or fields[0] in result:
            raise ValueError(f"invalid or duplicate RPM owner row {number}")
        if fields[1] not in {"owned", "unowned"} or (fields[1] == "owned" and not fields[2]):
            raise ValueError(f"invalid RPM owner status at row {number}")
        result[fields[0]] = fields[1] if fields[1] == "unowned" else f"{fields[1]}:{fields[2]}"
    return result


def paths(path: Path) -> set[str]:
    found: set[str] = set()
    for number, value in enumerate(path.read_text().splitlines(), 1):
        if not value:
            continue
        normalized = str(PurePosixPath(value))
        if not normalized.startswith("/") or ".." in PurePosixPath(value).parts:
            raise ValueError(f"unsafe path row {number}: {value}")
        if normalized in found:
            raise ValueError(f"duplicate path row {number}: {normalized}")
        found.add(normalized)
    return found


def source_checks(inputs: dict[str, Any], package: dict[str, str], source_name: str,
                  source_key: str, expected_deb_sha256: str, expected_release: str) -> list[str]:
    errors: list[str] = []
    if inputs.get("source") != source_name:
        errors.append(f"source mismatch: {inputs.get('source')!r} != {source_name!r}")
    if str(inputs.get("key_fingerprint", "")).upper() != source_key.upper():
        errors.append("signed APT source-key fingerprint mismatch")
    if not re.fullmatch(r"[0-9A-F]{40,64}", source_key.upper()):
        errors.append("malformed or missing signed APT source-key fingerprint")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_deb_sha256.lower()):
        errors.append("malformed or missing expected signed APT DEB digest")
    for key in ("inrelease_sha256", "index_sha256"):
        digest = str(inputs.get(key, ""))
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"missing or malformed signed source {key}")
    row = inputs.get("packages", {}).get(package["name"])
    if not isinstance(row, dict):
        errors.append(f"signed source manifest has no package {package['name']}")
    else:
        rpm_source_arch = "all" if package["arch"] == "noarch" else package["arch"]
        source_version = str(row.get("version"))
        try:
            source_epoch, source_rpm_version, source_rpm_release = APT.rpm_version(source_version)
        except Exception as error:
            errors.append(f"signed APT version cannot be mapped to RPM EVR: {error}")
        else:
            if (package["epoch"], package["version"], package["release"]) != (
                source_epoch, source_rpm_version, source_rpm_release
            ):
                errors.append("RPM EVR does not match canonical signed APT version mapping")
            if expected_release != source_rpm_release:
                errors.append("expected RPM release does not match canonical signed APT version mapping")
        if str(row.get("architecture")) != rpm_source_arch:
            errors.append("RPM architecture does not match signed APT package architecture")
        if str(row.get("sha256", "")).lower() != expected_deb_sha256.lower():
            errors.append("signed APT DEB digest differs from the pinned expected digest")
    if package["release"] != expected_release:
        errors.append(f"RPM release mismatch: {package['release']} != {expected_release}")
    return errors


def build_plan(*, rpm_path: Path, package_label: str, entries: list[Any], observed: dict[str, str],
               source_inputs: dict[str, Any], source_name: str, source_key: str,
               expected_deb_sha256: str, expected_release: str,
               dpkg_record_text: str, dpkg_paths: set[str], owners: dict[str, str],
               installed_nevras: set[str], rootfs: Path, runtime_uid: int, runtime_gid: int,
               scriptlets_empty: bool, rpm_signature_ok: bool, rpm_signer_fingerprint: str) -> dict[str, Any]:
    package = parse_nevra(package_label)
    errors = source_checks(source_inputs, package, source_name, source_key,
                           expected_deb_sha256, expected_release)
    rpm_paths = {entry.path for entry in entries}
    if len(rpm_paths) != len(entries):
        errors.append("duplicate RPM payload path")
    if set(observed) != rpm_paths:
        errors.append("runtime snapshot path set differs from RPM header")
    if set(owners) != rpm_paths:
        errors.append("RPM owner snapshot path set differs from RPM header")
    duplicate_owners = sorted(path for path, owner in owners.items() if owner != "unowned")
    if package_label in installed_nevras:
        errors.append(f"duplicate RPM NEVRA already installed: {package_label}")
    if not scriptlets_empty:
        errors.append("RPM contains scriptlets; baseline metadata registration is refused")
    if not rpm_signature_ok:
        errors.append("RPM signature was not verified with the retained public key")
    if not re.fullmatch(r"[0-9A-F]{40,64}", rpm_signer_fingerprint.upper()):
        errors.append("malformed or missing ephemeral RPM signer fingerprint")

    record = parse_record(dpkg_record_text)
    status = "rejected"
    implicit_ancestors: list[str] = []
    if record is None:
        present = {path: state for path, state in observed.items() if state != "absent"}
        non_directory_paths = {entry.path for entry in entries if not stat.S_ISDIR(entry.mode)}
        present_files = sorted(path for path in present if path in non_directory_paths)
        if present_files:
            errors.append(f"DPKG package absent but a candidate payload file already exists: {present_files[0]}")
        present_dirs = {entry.path: entry for entry in entries
                        if stat.S_ISDIR(entry.mode) and entry.path in present}
        for path in present_dirs:
            if not any(candidate.startswith(path.rstrip("/") + "/") for candidate in non_directory_paths):
                errors.append(f"DPKG package absent but an unrelated candidate directory already exists: {path}")
        if present_dirs and not errors:
            errors.extend(BASELINE.validate(list(present_dirs.values()),
                                            {path: present[path] for path in present_dirs},
                                            runtime_uid, runtime_gid))
        invalid_owned_paths = sorted(
            path for path, owner in owners.items()
            if owner != "unowned" and path not in present_dirs
        )
        if invalid_owned_paths:
            errors.append(f"DPKG package absent but a non-directory candidate path has an RPM owner: {invalid_owned_paths[0]}")
        if not errors:
            status = "no_base_overlap"
    else:
        if duplicate_owners:
            errors.append(f"payload path already has an RPM owner: {duplicate_owners[0]}")
        if record["name"] != package["name"]:
            errors.append("installed DPKG package name mismatch")
        source_version = str(source_inputs.get("packages", {}).get(package["name"], {}).get("version", ""))
        if record["version"] != source_version:
            errors.append("installed DPKG package version mismatch")
        expected_source_arch = "all" if package["arch"] == "noarch" else package["arch"]
        if record["architecture"] != expected_source_arch:
            errors.append("installed DPKG package architecture mismatch")
        if record["status"] != "install ok installed":
            errors.append("DPKG package is not fully installed")

        # Only an exact installed DPKG identity is eligible for registration.
        # The full RPM payload must then match the live guest, including every
        # digest, file type, symlink target, mode, and mapped owner.
        errors.extend(BASELINE.validate(entries, observed, runtime_uid, runtime_gid))

        missing = sorted(rpm_paths - dpkg_paths)
        extras = sorted(dpkg_paths - rpm_paths)
        if missing:
            errors.append(f"DPKG file list is missing RPM payload path: {missing[0]}")
        for path in extras:
            is_ancestor = path == "/" or any(candidate.startswith(path.rstrip("/") + "/") for candidate in rpm_paths)
            filesystem_path = rootfs / path.lstrip("/")
            if not is_ancestor or not filesystem_path.is_dir():
                errors.append(f"DPKG-only row is not a real implicit directory ancestor: {path}")
            else:
                implicit_ancestors.append(path)
        if not errors:
            status = "eligible"

    rpm_sha256 = hashlib.sha256(rpm_path.read_bytes()).hexdigest()
    source_row = source_inputs.get("packages", {}).get(package["name"], {})
    inventory = [
        {"path": entry.path, "mode": entry.mode, "digest": entry.digest,
         "digest_algo": entry.digest_algo, "linkto": entry.linkto,
         "user": entry.user, "group": entry.group}
        for entry in sorted(entries, key=lambda item: item.path)
    ]
    inventory_sha256 = hashlib.sha256(
        json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    source_manifest_sha256 = hashlib.sha256(
        json.dumps(source_inputs, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    plan = {
        "schema": 1,
        "status": status,
        "registration_allowed": status == "eligible",
        "action": "rpm --justdb --noscripts" if status == "eligible" else None,
        "rpm_nevra": package_label,
        "rpm_sha256": rpm_sha256,
        "rpm_signer_fingerprint": rpm_signer_fingerprint.upper(),
        "source": {
            "repository": source_name,
            "key_fingerprint": source_key.upper(),
            "inrelease_sha256": source_inputs.get("inrelease_sha256"),
            "packages_index_sha256": source_inputs.get("index_sha256"),
            "package_version": source_row.get("version"),
            "package_architecture": source_row.get("architecture"),
            "deb_sha256": source_row.get("sha256"),
            "verified_inputs_sha256": source_manifest_sha256,
        },
        "dpkg_identity": record,
        "payload_path_count": len(entries),
        "rpm_file_inventory_sha256": inventory_sha256,
        "implicit_directory_ancestors": sorted(set(implicit_ancestors)),
        "preexisting_unowned_directory_ancestors": sorted(
            path for path, state in observed.items()
            if record is None and state != "absent" and
            any(entry.path == path and stat.S_ISDIR(entry.mode) for entry in entries)
        ),
        "preexisting_directory_rpm_owners": {
            path: owners[path] for path in sorted(owners)
            if record is None and path in observed and observed[path] != "absent" and owners[path] != "unowned"
        },
        "existing_rpm_owner_count": len(duplicate_owners),
        "error_count": len(errors),
        "errors": errors,
        "writes_performed": False,
    }
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rpm")
    parser.add_argument("snapshot")
    parser.add_argument("runtime_uid", type=int)
    parser.add_argument("runtime_gid", type=int)
    parser.add_argument("--source-inputs", required=True)
    parser.add_argument("--source-name", required=True)
    parser.add_argument("--source-key-fingerprint", required=True)
    parser.add_argument("--expected-deb-sha256", required=True)
    parser.add_argument("--expected-release", required=True)
    parser.add_argument("--dpkg-record", required=True)
    parser.add_argument("--dpkg-file-list", required=True)
    parser.add_argument("--rpm-owners", required=True)
    parser.add_argument("--installed-nevras", required=True)
    parser.add_argument("--rootfs", required=True)
    parser.add_argument("--scriptlets-report", required=True)
    parser.add_argument("--signature-report", required=True)
    parser.add_argument("--rpm-signer-fingerprint", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    try:
        package, entries = BASELINE.read_rpm(Path(args.rpm))
        inputs = json.loads(Path(args.source_inputs).read_text())
        observed = BASELINE.read_snapshot(Path(args.snapshot))
        plan = build_plan(
            rpm_path=Path(args.rpm), package_label=package, entries=entries,
            observed=observed, source_inputs=inputs, source_name=args.source_name,
            source_key=args.source_key_fingerprint, expected_deb_sha256=args.expected_deb_sha256,
            expected_release=args.expected_release,
            dpkg_record_text=Path(args.dpkg_record).read_text(),
            dpkg_paths=paths(Path(args.dpkg_file_list)), owners=parse_owners(Path(args.rpm_owners).read_text()),
            installed_nevras=set(Path(args.installed_nevras).read_text().splitlines()),
            rootfs=Path(args.rootfs), runtime_uid=args.runtime_uid, runtime_gid=args.runtime_gid,
            scriptlets_empty=not Path(args.scriptlets_report).read_text().strip(),
            rpm_signature_ok="digests signatures OK" in Path(args.signature_report).read_text(),
            rpm_signer_fingerprint=args.rpm_signer_fingerprint,
        )
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"baseline registration preflight failed: {error}", file=sys.stderr)
        return 1
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(plan, sort_keys=True, indent=2) + "\n")
    if plan["status"] == "rejected":
        for error in plan["errors"]:
            print(error, file=sys.stderr)
        return 1
    if plan["status"] == "no_base_overlap":
        print(f"no base overlap for {plan['rpm_nevra']}: DPKG package absent and all {plan['payload_path_count']} candidate paths absent; no registration")
        return 0
    print(f"eligible exact base registration {plan['rpm_nevra']}: {plan['payload_path_count']} paths; {len(plan['implicit_directory_ancestors'])} implicit directory ancestors; source and RPM signatures verified; writes performed: no")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
