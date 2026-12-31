#!/usr/bin/env python3
"""Repackage a locally built Termux DEB as a disposable, test-signed RPM.

This deliberately does not attest that the DEB came from a signed APT index.
It verifies a build provenance record, exact DEB digest/control fields, and an
independently generated payload manifest before calling the project's normal
DEB-to-RPM writer.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CONVERTER_PATH = ROOT / "scripts/termux-apt-to-rpm.py"
SPEC = importlib.util.spec_from_file_location("termux_apt_to_rpm", CONVERTER_PATH)
CONVERTER = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(CONVERTER)


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def control(deb: Path) -> dict[str, str]:
    raw = subprocess.run(["dpkg-deb", "--field", str(deb)], check=True, text=True,
                         stdout=subprocess.PIPE).stdout
    return CONVERTER.parse_deb822(raw)[0]


def payload_manifest(deb: Path, scratch: Path) -> list[dict[str, object]]:
    payload = scratch / "payload"
    import shutil
    shutil.rmtree(payload, ignore_errors=True)
    payload.mkdir(parents=True, exist_ok=True)
    subprocess.run(["dpkg-deb", "--extract", str(deb), str(payload)], check=True)
    rows = []
    for p in sorted(payload.rglob("*")):
        rel = p.relative_to(payload).as_posix()
        st = p.lstat()
        row: dict[str, object] = {"path": rel, "mode": stat.S_IMODE(st.st_mode)}
        if stat.S_ISLNK(st.st_mode):
            row.update(type="symlink", target=os.readlink(p))
        elif stat.S_ISDIR(st.st_mode):
            row["type"] = "directory"
        elif stat.S_ISREG(st.st_mode):
            row.update(type="file", size=st.st_size, sha256=sha(p))
        else:
            raise ValueError(f"unsupported payload object: {rel}")
        rows.append(row)
    return rows


def validate_payload_manifest(actual_files: list[dict[str, object]], manifest: dict) -> None:
    if actual_files != manifest.get("files"):
        raise ValueError("DEB payload differs from the pinned file manifest")


def validate(actual_sha: str, fields: dict[str, str], manifest: dict,
             provenance: dict, expected_sha: str) -> None:
    if actual_sha != expected_sha or provenance.get("deb_sha256") != expected_sha:
        raise ValueError("DEB SHA-256 does not match pinned local-build identity")
    identity = {key: fields.get(key) for key in ("Package", "Version", "Architecture")}
    if any(provenance.get(key.lower()) != val for key, val in identity.items()):
        raise ValueError("DEB control identity differs from local-build provenance")
    if provenance.get("trust") != "local-build-test-only" or not provenance.get("termux_packages_commit"):
        raise ValueError("provenance must explicitly identify a local test build")
    if fields.get("Depends", "") != provenance.get("depends"):
        raise ValueError("DEB dependency field differs from pinned provenance")
    if manifest.get("deb_sha256") != expected_sha or manifest.get("identity") != identity:
        raise ValueError("payload manifest is missing or bound to another DEB")
    if not isinstance(manifest.get("files"), list) or not manifest["files"]:
        raise ValueError("payload manifest is missing or empty")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deb", type=Path, required=True)
    ap.add_argument("--sha256", required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--provenance", type=Path, required=True)
    ap.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    try:
        fields = control(args.deb)
        prov = json.loads(args.provenance.read_text())
        manifest = json.loads(args.manifest.read_text())
        validate(sha(args.deb), fields, manifest, prov, args.sha256)
        scratch = args.work / "manifest-check"
        actual_files = payload_manifest(args.deb, scratch)
        validate_payload_manifest(actual_files, manifest)
        package = {**fields, "SHA256": args.sha256, "Filename": args.deb.name}
        rpm = CONVERTER.write_rpm(package, args.deb, args.out, args.work, args.arch)
        print(f"local-build-only RPM: {rpm.name}")
        print(f"DEB SHA256: {args.sha256}")
        print(f"RPM SHA256: {sha(rpm)}")
    except (ValueError, OSError, subprocess.CalledProcessError, json.JSONDecodeError,
            CONVERTER.ConversionError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
