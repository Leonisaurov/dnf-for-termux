#!/usr/bin/env python3
"""Prepare or finalize a source-scoped, no-upload Release catalog rehearsal."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STACK_MODULE = importlib.machinery.SourceFileLoader(
    "resolve_project_stack", str(ROOT / "scripts/resolve-project-stack.py")
).load_module()


class CatalogError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise CatalogError(f"cannot read JSON {path}: {error}") from error
    if not isinstance(value, dict):
        raise CatalogError(f"expected a JSON object in {path}")
    return value


def run(command: list[str], *, env: dict | None = None) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True, env=env)
    if result.returncode:
        raise CatalogError(f"command failed ({' '.join(command[:4])}): {result.stderr.strip()}")
    return result.stdout.strip()


def gpg_fingerprints(public_key: Path) -> list[str]:
    output = run(["gpg", "--batch", "--with-colons", "--show-keys", str(public_key)])
    return [line.split(":")[9] for line in output.splitlines()
            if line.startswith("fpr:") and len(line.split(":")) > 9]


def verify_detached(signature: Path, signed_file: Path, public_key: Path, expected_fingerprint: str) -> None:
    fingerprints = gpg_fingerprints(public_key)
    if fingerprints != [expected_fingerprint]:
        raise CatalogError(f"verification key fingerprint mismatch: {fingerprints}")
    with tempfile.TemporaryDirectory(prefix="dnf-release-catalog-gpg-") as folder:
        home = Path(folder) / "gnupg"
        home.mkdir(mode=0o700)
        env = dict(os.environ, GNUPGHOME=str(home))
        run(["gpg", "--batch", "--import", str(public_key)], env=env)
        run(["gpg", "--batch", "--verify", str(signature), str(signed_file)], env=env)


def rpm_identity(path: Path) -> dict[str, str]:
    output = run(["rpm", "-qp", "--qf", "%{NAME}|%{EPOCHNUM}|%{VERSION}|%{RELEASE}|%{ARCH}", str(path)])
    fields = output.split("|")
    if len(fields) != 5 or not fields[0] or not fields[2] or not fields[3] or not fields[4]:
        raise CatalogError(f"invalid RPM NEVRA metadata in {path}")
    return {"name": fields[0], "epoch": fields[1] if fields[1] not in {"(none)", ""} else "0",
            "rpm_version": fields[2], "rpm_release": fields[3], "rpm_arch": fields[4]}


def verify_rpm(path: Path, rpm_dbpath: Path) -> None:
    output = run(["rpm", "--dbpath", str(rpm_dbpath), "-K", str(path)])
    if "signatures OK" not in output:
        raise CatalogError(f"RPM signature did not verify: {path}")


def safe_source(source: str, sources: dict) -> dict:
    if source not in sources or not re.fullmatch(r"termux-[a-z0-9-]+", source):
        raise CatalogError(f"invalid or unregistered source ID: {source}")
    return sources[source]


def verify_staged_inputs(staged_root: Path, pins: dict, sources: dict,
                         policy_path: Path, roster_path: Path) -> tuple[dict, dict]:
    artifact = pins["input_artifact"]
    schedule_path = staged_root / "global-schedule-aarch64.json"
    manifest_path = staged_root / "global-out/source-manifest.json"
    signature_path = staged_root / "global-out/source-manifest.json.asc"
    public_key = staged_root / "global-out/fixture-public.gpg"
    checkpoint_path = staged_root / "global-checkpoint.json"
    schedule = read_json(schedule_path)
    manifest = read_json(manifest_path)
    checkpoint = read_json(checkpoint_path)
    if sha256(schedule_path) != artifact["schedule_sha256"]:
        raise CatalogError("staged global schedule hash differs from pinned input")
    if schedule.get("arch") != pins["arch"] or manifest.get("arch") != pins["arch"]:
        raise CatalogError("staged artifact architecture differs from release rehearsal target")
    if schedule.get("converter_identity_sha256") != artifact["converter_identity_sha256"]:
        raise CatalogError("staged converter identity differs from pin")
    if canonical_sha256(schedule.get("converter_identity")) != artifact["converter_identity_sha256"]:
        raise CatalogError("staged converter identity payload does not hash to its pin")
    if manifest.get("source_registry") != sources.get("source_registry"):
        raise CatalogError("staged source registry differs from current registry pin")
    if manifest.get("artifact_state") != "rpms-signed-and-hashed":
        raise CatalogError("input manifest is not finalized after RPM signing")
    if manifest.get("package_count") != len(manifest.get("packages", [])):
        raise CatalogError("input manifest package count mismatch")
    verify_detached(signature_path, manifest_path, public_key, artifact["manifest_signer_fingerprint"])
    if checkpoint.get("arch") != pins["arch"] or checkpoint.get("plan_sha256") != canonical_sha256(schedule):
        raise CatalogError("staged checkpoint does not match immutable schedule")
    if checkpoint.get("converter_sha256") != schedule.get("converter_identity"):
        raise CatalogError("staged checkpoint converter differs from immutable schedule")
    if sha256(policy_path) != schedule["converter_identity"].get("bootstrap_target_policy"):
        raise CatalogError("bootstrap target policy differs from staged converter identity")
    if sha256(roster_path) != schedule["converter_identity"].get("bootstrap_directory_roster"):
        raise CatalogError("bootstrap directory roster differs from staged converter identity")
    return schedule, manifest


def prepare_views(args: argparse.Namespace, pins: dict, sources: dict) -> dict:
    staged_root = Path(args.staged_root).resolve()
    pair_root = Path(args.box2d_root).resolve()
    views = Path(args.views_dir).resolve()
    if views.exists() and any(views.iterdir()):
        raise CatalogError(f"source view output directory is not empty: {views}")
    schedule, manifest = verify_staged_inputs(
        staged_root, pins, sources, Path(args.policy).resolve(), Path(args.roster).resolve()
    )
    pair_manifest_path = pair_root / "box2d-source-pair.json"
    pair_manifest = read_json(pair_manifest_path)
    pair_signature = Path(args.box2d_signature).resolve()
    verify_detached(pair_signature, pair_manifest_path, Path(args.rehearsal_public_key).resolve(),
                    args.rehearsal_signer_fingerprint)
    if pair_manifest.get("source_registry") != sources.get("source_registry"):
        raise CatalogError("Box2D pair source registry differs from current source registry")
    if pair_manifest.get("converter_identity_sha256") != pins["input_artifact"]["converter_identity_sha256"]:
        raise CatalogError("Box2D converter identity differs from staged artifact pin")
    if pair_manifest.get("converter_sha256") != schedule.get("converter_identity"):
        raise CatalogError("Box2D converter detail differs from staged converter detail")
    expected_pair = pins["box2d"]
    pair_rows = pair_manifest.get("packages", [])
    if len(pair_rows) != 2 or {row.get("source") for row in pair_rows} != set(expected_pair):
        raise CatalogError("Box2D pair must contain exactly one main and one X11 package")

    dbpath = Path(args.rpm_dbpath).resolve()
    dbpath.mkdir(parents=True, exist_ok=True)
    run(["rpm", "--dbpath", str(dbpath), "--initdb"])
    staged_key = staged_root / "global-out/fixture-public.gpg"
    run(["rpm", "--dbpath", str(dbpath), "--import", str(staged_key)])
    rehearsal_key = Path(args.rehearsal_public_key).resolve()
    run(["rpm", "--dbpath", str(dbpath), "--import", str(rehearsal_key)])
    views.mkdir(parents=True, exist_ok=True)
    seen_source_names: set[tuple[str, str, str]] = set()
    base_rows = []
    staged_dir = staged_root / "global-out"
    cache_root = staged_root / "rpm-cache"
    for row in manifest["packages"]:
        source, arch, name = row.get("source", ""), row.get("architecture", ""), row.get("name", "")
        source_config = safe_source(source, sources["sources"])
        if arch not in {pins["arch"], "all"} or not re.fullmatch(r"[0-9a-f]{64}", row.get("deb_sha256", "")):
            raise CatalogError(f"invalid staged package architecture or DEB checksum: {source}/{name}")
        if row.get("converter_sha256") != schedule["converter_identity"]:
            raise CatalogError(f"staged package converter mismatch: {source}/{name}")
        if row.get("abi") != source_config["abi"] or row.get("priority") != source_config["priority"]:
            raise CatalogError(f"staged package source ABI/priority mismatch: {source}/{name}")
        key = (source, pins["arch"], name)
        if key in seen_source_names:
            raise CatalogError(f"duplicate name in one source/architecture view: {source}/{name}")
        seen_source_names.add(key)
        signed = staged_dir / source / row["rpm_filename"]
        unsigned = cache_root / source / row["rpm_filename"]
        if signed.is_symlink() or not signed.is_file() or sha256(signed) != row.get("rpm_sha256_signed"):
            raise CatalogError(f"signed staged RPM does not match manifest: {source}/{name}")
        if unsigned.is_symlink() or not unsigned.is_file() or sha256(unsigned) != row.get("rpm_sha256_unsigned"):
            raise CatalogError(f"unsigned staged cache does not match manifest: {source}/{name}")
        verify_rpm(signed, dbpath)
        identity = rpm_identity(signed)
        if identity["name"] != name:
            raise CatalogError(f"staged RPM name differs from source manifest: {source}/{name}")
        destination = views / source / row["rpm_filename"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(unsigned, destination)
        base_rows.append({**row, "rpm_identity": identity,
                          "source_artifact_rpm_sha256_signed": row["rpm_sha256_signed"]})

    for row in pair_rows:
        source = row.get("source", "")
        pin = expected_pair.get(source)
        source_config = safe_source(source, sources["sources"])
        if not pin or row.get("name") != "box2d" or row.get("target_arch") != pins["arch"]:
            raise CatalogError(f"invalid Box2D identity for source {source}")
        for field, actual in (("version", row.get("deb_version")), ("architecture", row.get("deb_architecture")),
                              ("deb_sha256", row.get("deb_sha256")),
                              ("inrelease_sha256", row.get("inrelease_sha256")),
                              ("index_sha256", row.get("index_sha256")),
                              ("key_fingerprint", row.get("apt_key_fingerprint"))):
            if pin[field] != actual:
                raise CatalogError(f"{source}/box2d {field} differs from signed-input pin")
        if row.get("source_abi") != source_config["abi"] or row.get("source_priority") != source_config["priority"]:
            raise CatalogError(f"{source}/box2d source ABI/priority mismatch")
        if row.get("converter_sha256") != schedule["converter_identity"]:
            raise CatalogError(f"{source}/box2d converter detail mismatch")
        rpm_path = pair_root / source / row["rpm_filename"]
        if rpm_path.is_symlink() or not rpm_path.is_file() or sha256(rpm_path) != row.get("rpm_sha256_unsigned"):
            raise CatalogError(f"unsigned Box2D RPM does not match conversion manifest: {source}")
        identity = rpm_identity(rpm_path)
        if identity["name"] != "box2d" or identity["rpm_arch"] != pins["arch"]:
            raise CatalogError(f"converted Box2D RPM identity mismatch for {source}")
        key = (source, pins["arch"], "box2d")
        if key in seen_source_names:
            raise CatalogError(f"Box2D duplicates an existing package in source view {source}")
        seen_source_names.add(key)
        destination = views / source / row["rpm_filename"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rpm_path, destination)
    report = {"schema": 1, "arch": pins["arch"], "source_registry": sources["source_registry"],
              "converter_identity_sha256": pins["input_artifact"]["converter_identity_sha256"],
              "staged_package_count": len(base_rows), "box2d_package_count": len(pair_rows),
              "staged_rows": base_rows, "box2d_manifest": str(pair_manifest_path),
              "rpm_dbpath": str(dbpath)}
    (views / "rehearsal-inputs.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def finalize_catalog(args: argparse.Namespace, pins: dict, sources: dict) -> dict:
    staged_root = Path(args.staged_root).resolve()
    pair_root = Path(args.box2d_root).resolve()
    views = Path(args.views_dir).resolve()
    out = Path(args.output_dir).resolve()
    inputs = read_json(views / "rehearsal-inputs.json")
    staged_manifest = read_json(staged_root / "global-out/source-manifest.json")
    schedule = read_json(staged_root / "global-schedule-aarch64.json")
    pair_manifest = read_json(pair_root / "box2d-source-pair.json")
    rehearsal_key = Path(args.rehearsal_public_key).resolve()
    signer = args.rehearsal_signer_fingerprint
    verify_detached(Path(args.box2d_signature).resolve(), pair_root / "box2d-source-pair.json",
                    rehearsal_key, signer)
    dbpath = Path(args.rpm_dbpath).resolve()
    run(["rpm", "--dbpath", str(dbpath), "--import", str(rehearsal_key)])

    pair_by_key = {(row["source"], row["name"], row["deb_sha256"]): row
                   for row in pair_manifest["packages"]}
    rows = []
    seen_source_names: set[tuple[str, str, str]] = set()
    source_view_keys: dict[str, list[str]] = {}
    for base in inputs["staged_rows"]:
        source, name, deb_sha = base["source"], base["name"], base["deb_sha256"]
        view = safe_source(source, sources["sources"])
        path = views / source / base["rpm_filename"]
        record = make_release_record(path, base, source, view, pins, signer, dbpath,
                                     input_signed_sha=base["source_artifact_rpm_sha256_signed"])
        add_unique_source_name(seen_source_names, source, pins["arch"], name)
        rows.append(record)
        source_view_keys.setdefault(source, []).append(record["identity_sha256"])
    for pair in pair_manifest["packages"]:
        source, name, deb_sha = pair["source"], pair["name"], pair["deb_sha256"]
        source_config = safe_source(source, sources["sources"])
        path = views / source / pair["rpm_filename"]
        record = make_release_record(path, pair, source, source_config, pins, signer, dbpath)
        add_unique_source_name(seen_source_names, source, pins["arch"], name)
        rows.append(record)
        source_view_keys.setdefault(source, []).append(record["identity_sha256"])
    if len(rows) != inputs["staged_package_count"] + inputs["box2d_package_count"]:
        raise CatalogError("final source-scoped record count differs from prepared views")

    by_source_name: dict[tuple[str, str], list[str]] = {}
    by_name: dict[str, dict[str, str]] = {}
    by_identity = {}
    for row in rows:
        ident = row["identity"]
        source, name = ident["source"], ident["name"]
        by_source_name.setdefault((source, name), []).append(row["identity_sha256"])
        by_name.setdefault(name, {})[source] = row["identity_sha256"]
        if row["identity_sha256"] in by_identity:
            raise CatalogError("duplicate full package identity in rehearsal output")
        by_identity[row["identity_sha256"]] = row
    if any(len(values) != 1 for values in by_source_name.values()):
        raise CatalogError("more than one install identity appears within a source view")
    collisions = [{"name": name, "source_identities": source_map}
                  for name, source_map in sorted(by_name.items()) if len(source_map) > 1]

    asset_dir = out / "assets"
    asset_dir.mkdir(parents=True, exist_ok=True)
    asset_rows = []
    contract = pins["release_contract"]
    limit = int(contract["max_assets_per_release"])
    for row in rows:
        ident = row["identity"]
        source = ident["source"]
        safe_name = re.sub(r"[^A-Za-z0-9_.+-]", "_", ident["name"])
        filename = f"{source}--{safe_name}--{row['identity_sha256'][:20]}.rpm"
        chunk_index = len(asset_rows) // limit + 1
        base_tag = contract["rehearsal_tag"]
        tag = base_tag if chunk_index == 1 else f"{base_tag}-{chunk_index:03d}"
        base_url = f"https://github.com/{contract['repository']}/releases/download/{tag}"
        local_asset = asset_dir / filename
        repo_rpm = views / source / row["rpm_filename"]
        shutil.copyfile(repo_rpm, local_asset)
        if sha256(local_asset) != row["rpm_sha256"] or local_asset.stat().st_size != row["rpm_size"]:
            raise CatalogError(f"local rehearsal asset does not match signed RPM: {source}/{ident['name']}")
        url = f"{base_url}/{filename}"
        row["asset"] = {"filename": filename, "intended_url": url,
                        "local_path": str(local_asset.relative_to(out)),
                        "local_resolves": local_asset.is_file()}
        if row["rpm_size"] >= contract["max_asset_bytes"]:
            raise CatalogError(f"asset exceeds the Release per-file size limit: {filename}")
        asset_rows.append({"identity_sha256": row["identity_sha256"], "source": source,
                           "name": ident["name"], "filename": filename,
                           "intended_url": url, "rpm_sha256": row["rpm_sha256"],
                           "rpm_size": row["rpm_size"], "local_path": row["asset"]["local_path"]})
    urls = [item["intended_url"] for item in asset_rows]
    if len(urls) != len(set(urls)):
        raise CatalogError("two source identities resolve to the same intended Release URL")

    source_views = {}
    for source, keys in sorted(source_view_keys.items()):
        source_config = safe_source(source, sources["sources"])
        repomd = views / source / "repodata/repomd.xml"
        repomd_sig = views / source / "repodata/repomd.xml.asc"
        if not repomd.is_file() or not repomd_sig.is_file():
            raise CatalogError(f"source view lacks signed repository metadata: {source}")
        verify_detached(repomd_sig, repomd, rehearsal_key, signer)
        source_rows = [by_identity[key] for key in keys]
        view_doc = {"schema": 2, "source": source, "abi": source_config["abi"],
                    "priority": source_config["priority"], "target_arch": pins["arch"],
                    "packages": sorted(keys),
                    "repository_metadata": {"repomd_sha256": sha256(repomd),
                                            "repomd_signature_sha256": sha256(repomd_sig)},
                    "package_count": len(source_rows)}
        view_path = views / source / "catalog.json"
        view_path.write_text(json.dumps(view_doc, indent=2, sort_keys=True) + "\n")
        source_views[source] = view_doc

    asset_count = len(asset_rows)
    chunks = []
    for start in range(0, asset_count, limit):
        items = asset_rows[start:start + limit]
        chunks.append({"chunk": start // limit + 1, "asset_count": len(items),
                       "total_rpm_bytes": sum(item["rpm_size"] for item in items),
                       "identity_keys": [item["identity_sha256"] for item in items]})
    stack_names = list(STACK_MODULE.STACK)
    catalog = {
        "schema": 2,
        "catalog_kind": "source-scoped-release-rehearsal",
        "arch": pins["arch"],
        "source_registry": sources["source_registry"],
        "converter_identity_sha256": pins["input_artifact"]["converter_identity_sha256"],
        "bootstrap_target_policy_sha256": schedule["converter_identity"]["bootstrap_target_policy"],
        "bootstrap_directory_roster_sha256": schedule["converter_identity"]["bootstrap_directory_roster"],
        "input_artifact": pins["input_artifact"],
        "package_count": len(rows),
        "packages_by_identity": by_identity,
        "source_views": source_views,
        "source_name_collisions": collisions,
        "resolution_precedence": {
            "project_stack_priority": 1000,
            "project_stack_package_names": stack_names,
            "project_stack_rpms_included": False,
            "source_scope_policy": "source-qualified views; duplicate names remain separate and are never flattened",
            "optional_source_priority_is_metadata_only": True,
        },
        "release_contract": pins["release_contract"],
    }
    plan = {"schema": 1, "upload_performed": False, "release_count": len(chunks),
            "asset_count": asset_count, "chunks": chunks, "assets": asset_rows}
    out.mkdir(parents=True, exist_ok=True)
    (out / "release-catalog.json").write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n")
    (out / "asset-plan.json").write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n")
    return {"package_count": len(rows), "all_rpm_signatures_verified": True,
            "all_repomd_signatures_verified": True,
            "source_counts": {source: len(item["packages"])
            for source, item in source_views.items()}, "cross_source_duplicate_names": len(collisions),
            "asset_count": asset_count, "release_chunks": len(chunks),
            "rpm_bytes": sum(row["rpm_size"] for row in rows),
            "repomd_bytes": sum((views / source / "repodata/repomd.xml").stat().st_size
                                 for source in source_views),
            "assets_resolved_locally": sum(1 for item in asset_rows if (out / item["local_path"]).is_file()),
            "output_bytes": (out / "release-catalog.json").stat().st_size + (out / "asset-plan.json").stat().st_size}


def add_unique_source_name(seen: set[tuple[str, str, str]], source: str, arch: str, name: str) -> None:
    key = (source, arch, name)
    if key in seen:
        raise CatalogError(f"duplicate name in one source/architecture view: {source}/{name}")
    seen.add(key)


def make_release_record(path: Path, row: dict, source: str, source_config: dict,
                        pins: dict, signer: str, rpm_dbpath: Path,
                        input_signed_sha: str = "") -> dict:
    if path.is_symlink() or not path.is_file():
        raise CatalogError(f"missing rehearsal RPM: {path}")
    identity_rpm = rpm_identity(path)
    if identity_rpm["name"] != row["name"]:
        raise CatalogError(f"RPM name does not match source identity: {source}/{row['name']}")
    verify_rpm(path, rpm_dbpath)
    deb_arch = row.get("architecture", row.get("deb_architecture"))
    target_arch = pins["arch"]
    if deb_arch not in {target_arch, "all"}:
        raise CatalogError(f"source package architecture cannot target {target_arch}: {source}/{row['name']}")
    if identity_rpm["rpm_arch"] not in {target_arch, "noarch"}:
        raise CatalogError(f"rehearsal RPM has unexpected architecture: {path}")
    converter = row.get("converter_sha256")
    converter_hash = canonical_sha256(converter)
    if converter_hash != pins["input_artifact"]["converter_identity_sha256"]:
        raise CatalogError(f"package converter identity differs from pinned build: {source}/{row['name']}")
    policy_sha = converter["bootstrap_target_policy"]
    roster_sha = converter["bootstrap_directory_roster"]
    identity = {"source": source, "target_arch": target_arch,
                "name": row["name"], "deb_version": row.get("version", row.get("deb_version")),
                "deb_architecture": deb_arch, "deb_sha256": row["deb_sha256"],
                "rpm_epoch": identity_rpm["epoch"], "rpm_version": identity_rpm["rpm_version"],
                "rpm_release": identity_rpm["rpm_release"], "rpm_arch": identity_rpm["rpm_arch"],
                "converter_identity_sha256": converter_hash,
                "bootstrap_target_policy_sha256": policy_sha,
                "bootstrap_directory_roster_sha256": roster_sha}
    identity_sha = canonical_sha256(identity)
    return {"identity_sha256": identity_sha, "identity": identity,
            "source_abi": source_config["abi"], "source_priority": source_config["priority"],
            "rpm_filename": path.name, "rpm_sha256": sha256(path), "rpm_size": path.stat().st_size,
            "rpm_signer_fingerprint": signer,
            "unsigned_rpm_sha256": row.get("rpm_sha256_unsigned", ""),
            "source_artifact_rpm_sha256_signed": input_signed_sha,
            "source_snapshot_id": row.get("snapshot_id", ""),
            "source_inrelease_sha256": row.get("inrelease_sha256", ""),
            "source_index_sha256": row.get("index_sha256", "")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "finalize"))
    parser.add_argument("--pins", type=Path, required=True)
    parser.add_argument("--source-config", type=Path, default=ROOT / "config/termux-apt-sources.json")
    parser.add_argument("--staged-root", type=Path, required=True)
    parser.add_argument("--box2d-root", type=Path, required=True)
    parser.add_argument("--box2d-signature", type=Path, required=True)
    parser.add_argument("--views-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=ROOT / "config/termux-bootstrap-target-policy.json")
    parser.add_argument("--roster", type=Path, default=ROOT / "config/termux-bootstrap-owned-directories.txt")
    parser.add_argument("--rehearsal-public-key", type=Path, required=True)
    parser.add_argument("--rehearsal-signer-fingerprint", required=True)
    parser.add_argument("--rpm-dbpath", type=Path, required=True)
    args = parser.parse_args()
    try:
        pins = read_json(args.pins.resolve())
        sources = read_json(args.source_config.resolve())
        if args.phase == "prepare":
            result = prepare_views(args, pins, sources)
            print(json.dumps({"phase": "prepare", "staged_package_count": result["staged_package_count"],
                              "box2d_package_count": result["box2d_package_count"],
                              "source_views": sorted(
                                  {row["source"] for row in result["staged_rows"]} | set(pins["box2d"])
                              )}, sort_keys=True))
        else:
            result = finalize_catalog(args, pins, sources)
            print(json.dumps({"phase": "finalize", **result}, sort_keys=True))
    except (CatalogError, OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f"source-release-catalog: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
