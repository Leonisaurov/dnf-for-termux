#!/usr/bin/env python3
"""Convert the exact signed main/X11 Box2D variants for a local release rehearsal."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
APT = CANARY.APT


class Box2DError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build(pins_path: Path, config_path: Path, out: Path, work: Path) -> dict:
    pins = json.loads(pins_path.read_text())
    config = json.loads(config_path.read_text())
    arch = pins["arch"]
    expected_converter = {
        "apt_converter": sha256(ROOT / "scripts/termux-apt-to-rpm.py"),
        "bootstrap_directory_roster": sha256(ROOT / "config/termux-bootstrap-owned-directories.txt"),
        "bootstrap_target_policy": sha256(ROOT / "config/termux-bootstrap-target-policy.json"),
        "pipeline": sha256(ROOT / "scripts/resume-apt-source-pipeline.py"),
        "source_verifier": sha256(ROOT / "scripts/termux-apt-source-canary.py"),
        "target_arch": arch,
    }
    identity_sha = canonical_sha256(expected_converter)
    if identity_sha != pins["input_artifact"]["converter_identity_sha256"]:
        raise Box2DError("current converter/bootstrap identity differs from staged artifact pin")

    source_ids = sorted(pins["box2d"])
    indexes: dict[str, list[dict]] = {}
    verified: dict[str, dict] = {}
    for source_id in source_ids:
        source = config["sources"].get(source_id)
        if not source:
            raise Box2DError(f"unknown pinned source {source_id}")
        indexes[source_id], verified[source_id] = CANARY.source_packages(
            source_id, source, arch, config_path.parent
        )
        pin = pins["box2d"][source_id]
        for field, actual in (("inrelease_sha256", verified[source_id]["inrelease_sha256"]),
                              ("index_sha256", verified[source_id]["index_sha256"]),
                              ("key_fingerprint", verified[source_id]["key_fingerprint"])):
            if pin[field] != actual:
                raise Box2DError(f"{source_id}: current signed {field} differs from pin")

    selected: list[dict] = []
    out.mkdir(parents=True, exist_ok=True)
    for source_id in source_ids:
        pin = pins["box2d"][source_id]
        matches = [row for row in indexes[source_id]
                   if row["Package"] == "box2d" and row["Version"] == pin["version"]
                   and row["Architecture"] == pin["architecture"]
                   and row["SHA256"] == pin["deb_sha256"]]
        if len(matches) != 1:
            raise Box2DError(f"{source_id}: pinned Box2D identity does not match one signed index record")
        package = matches[0]
        closure = CANARY.resolve_dependency_closure(source_id, package, indexes, config["sources"], arch)
        if len(closure) != 1 or closure[0][0] != source_id or closure[0][1]["SHA256"] != package["SHA256"]:
            raise Box2DError(f"{source_id}/box2d unexpectedly requires an external source closure")
        deb = CANARY.fetch(f"{config['sources'][source_id]['base_url'].rstrip('/')}/{package['Filename']}")
        if hashlib.sha256(deb).hexdigest() != package["SHA256"]:
            raise Box2DError(f"{source_id}/box2d DEB digest differs from its signed Packages index")
        source_out = out / source_id
        source_out.mkdir(parents=True, exist_ok=True)
        package_work = work / source_id
        deb_path = package_work / Path(package["Filename"]).name
        deb_path.parent.mkdir(parents=True, exist_ok=True)
        deb_path.write_bytes(deb)
        rpm = APT.write_rpm(package, deb_path, source_out, package_work, arch)
        selected.append({
            "source": source_id,
            "source_abi": config["sources"][source_id]["abi"],
            "source_priority": config["sources"][source_id]["priority"],
            "target_arch": arch,
            "name": package["Package"],
            "deb_version": package["Version"],
            "deb_architecture": package["Architecture"],
            "deb_size": int(package["Size"]),
            "deb_sha256": package["SHA256"],
            "deb_filename": package["Filename"],
            "inrelease_sha256": verified[source_id]["inrelease_sha256"],
            "index_sha256": verified[source_id]["index_sha256"],
            "apt_key_fingerprint": verified[source_id]["key_fingerprint"],
            "converter_sha256": expected_converter,
            "converter_identity_sha256": identity_sha,
            "rpm_filename": rpm.name,
            "rpm_sha256_unsigned": sha256(rpm),
            "rpm_size_unsigned": rpm.stat().st_size,
        })
    report = {"schema": 1, "source_registry": config["source_registry"], "arch": arch,
              "converter_sha256": expected_converter,
              "converter_identity_sha256": identity_sha,
              "packages": selected}
    manifest = out / "box2d-source-pair.json"
    manifest.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pins", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = build(args.pins.resolve(), args.config.resolve(), args.out.resolve(), args.work.resolve())
    except (Box2DError, CANARY.CanaryError, APT.ConversionError, OSError, KeyError, ValueError,
            json.JSONDecodeError) as error:
        print(f"box2d-source-pair: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"arch": report["arch"], "converter_identity_sha256": report["converter_identity_sha256"],
                      "package_count": len(report["packages"]),
                      "sources": [row["source"] for row in report["packages"]]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
