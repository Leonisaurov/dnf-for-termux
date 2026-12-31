#!/usr/bin/env python3
"""Verify conflicting directory modes from current signed DEB source payloads."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "coinstall_directory_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()


def identity(row: dict) -> tuple[str, str, str, str, str]:
    return (row["source"], row["name"], row["version"], row["architecture"], row["deb_sha256"])


def active_policy(policy: dict, manifest: dict) -> dict:
    if (policy.get("schema") != 1 or policy.get("architecture") != "x86_64"
            or manifest.get("arch") != "x86_64"):
        raise ValueError("coinstall policy and manifest must both target x86_64")
    manifest_packages = manifest.get("packages", [])
    present = {identity(row) for row in manifest_packages}
    if len(present) != len(manifest_packages):
        raise ValueError("manifest contains duplicate source package identities")
    active = []
    for row in policy.get("paths", []):
        claims = row.get("claims", [])
        claim_ids = {identity(claim) for claim in claims}
        modes = {claim.get("source_tar_mode") for claim in claims}
        if len(claim_ids) < 2 or len(modes) < 2:
            raise ValueError("policy path does not describe a multi-package mode conflict")
        missing = claim_ids - present
        if missing:
            raise ValueError(f"directory policy claim is absent from signed manifest: {sorted(missing)}")
        active.append({"path": row["path"], "claims": claims})
    return {"schema": 1, "architecture": "x86_64", "source_registry": policy["source_registry"],
            "paths": active}


def verify_selected_closures(policy: dict, selected: dict) -> None:
    """Require every mode-conflict claim to be in the exact selected source closure set."""
    if selected.get("arch") != "x86_64":
        raise ValueError("selected closures must target x86_64")
    present = set()
    for closure in selected.get("root_closures", []):
        for row in closure.get("package_identities", []):
            present.add((row.get("source"), row.get("name"), row.get("version"),
                         row.get("architecture"), row.get("sha256", row.get("deb_sha256"))))
    for row in policy.get("paths", []):
        for claim in row.get("claims", []):
            key = identity(claim)
            if key not in present:
                raise ValueError(f"directory policy claim is absent from selected closures: {key}")


def permission_bits(text: str) -> int:
    if len(text) != 10 or text[0] != "d":
        raise ValueError(f"expected directory mode, got {text!r}")
    result = 0
    for offset, flag in ((1, 0o400), (2, 0o200), (3, 0o100),
                         (4, 0o040), (5, 0o020), (6, 0o010),
                         (7, 0o004), (8, 0o002), (9, 0o001)):
        if text[offset] != "-":
            result |= flag
    return result


def deb_directory_modes(deb: Path) -> dict[str, int]:
    result = subprocess.run(["dpkg-deb", "--contents", str(deb)], capture_output=True,
                            text=True, check=False)
    if result.returncode:
        raise ValueError(f"cannot list DEB payload {deb}: {result.stderr.strip()}")
    rows = {}
    for line in result.stdout.splitlines():
        columns = line.split()
        if len(columns) < 6 or not columns[0].startswith("d"):
            continue
        path = "/" + columns[-1].lstrip("./")
        rows[path.rstrip("/")] = permission_bits(columns[0])
    return rows


def verify_source_payloads(policy: dict, manifest: dict, config_path: Path,
                           config_dir: Path, deb_dir: Path) -> tuple[dict, dict]:
    active = active_policy(policy, manifest)
    config = json.loads(config_path.read_text())
    required = {identity(claim): claim for row in active["paths"] for claim in row["claims"]}
    indexes = {}
    proofs = {}
    for source in sorted({key[0] for key in required}):
        records, proof = CANARY.source_packages(source, config["sources"][source], "x86_64", config_dir)
        indexes[source] = records
        proofs[source] = {key: proof[key] for key in
                          ("key_fingerprint", "inrelease_sha256", "index_sha256", "index_url")}
    evidence = {"schema": 1, "arch": "x86_64", "source_proofs": proofs, "verified_debs": []}
    deb_dir.mkdir(parents=True, exist_ok=True)
    for key, claim in sorted(required.items()):
        source, name, version, arch, digest = key
        package = next((item for item in indexes[source]
                        if item["Package"] == name and item["Version"] == version
                        and item["Architecture"] == arch and item["SHA256"] == digest), None)
        if package is None:
            raise ValueError(f"exact source DEB identity absent from signed index: {key}")
        data = CANARY.fetch(f"{config['sources'][source]['base_url'].rstrip('/')}/{package['Filename']}")
        if hashlib.sha256(data).hexdigest() != digest or len(data) != int(package["Size"]):
            raise ValueError(f"signed source DEB digest or size mismatch: {source}/{name}")
        deb = deb_dir / f"{source}-{name}-{version}.deb"
        deb.write_bytes(data)
        for row in active["paths"]:
            matching = next((c for c in row["claims"] if identity(c) == key), None)
            if matching is None:
                continue
            actual = deb_directory_modes(deb).get(row["path"])
            expected = int(matching["source_tar_mode"], 8)
            if actual != expected:
                raise ValueError(f"source DEB directory mode mismatch: {name} {row['path']} "
                                 f"expected {expected:04o}, got {actual!r}")
            evidence["verified_debs"].append({"source": source, "name": name, "version": version,
                "architecture": arch, "deb_sha256": digest, "path": row["path"],
                "source_tar_mode": f"{actual:04o}", "filename": package["Filename"]})
    return active, evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--active-policy", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--deb-dir", type=Path, required=True)
    parser.add_argument("--selected-closures", type=Path)
    args = parser.parse_args()
    active, evidence = verify_source_payloads(json.loads(args.policy.read_text()),
        json.loads(args.manifest.read_text()), args.config, args.config.resolve().parent, args.deb_dir)
    if args.selected_closures:
        verify_selected_closures(json.loads(args.policy.read_text()),
                                 json.loads(args.selected_closures.read_text()))
    args.active_policy.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.active_policy.write_text(json.dumps(active, indent=2, sort_keys=True) + "\n")
    args.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"verified_source_deb_claims": len(evidence["verified_debs"]),
                      "active_shared_paths": [row["path"] for row in active["paths"]]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
