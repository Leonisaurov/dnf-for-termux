#!/usr/bin/env python3
"""Scan exact selected signed DEBs for shared directory mode conflicts."""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CANARY = importlib.machinery.SourceFileLoader(
    "source_directory_scan_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
PREFIX = "/data/data/com.termux/files/usr"
BASE_FETCH = CANARY.fetch


def fetch_with_bounded_retry(fetcher, url: str, sleep=time.sleep, attempts: int = 3) -> bytes:
    """Retry only a transient throttling/server response; keep trust checks unchanged."""
    for attempt in range(attempts):
        try:
            return fetcher(url)
        except Exception as error:
            message = str(error)
            match = re.search(r"HTTP Error (\d{3}):", message)
            code = int(match.group(1)) if match else 0
            transient = code == 429 or 500 <= code <= 599
            if not transient or attempt + 1 == attempts:
                raise
            sleep(2 ** attempt)
    raise AssertionError("unreachable retry state")


def selected_identities(selected: dict) -> list[tuple[str, str, str, str, str]]:
    if selected.get("arch") != "x86_64":
        raise ValueError("selected package closures must target x86_64")
    identities = set()
    for closure in selected.get("root_closures", []):
        for row in closure.get("package_identities", []):
            key = (row.get("source"), row.get("name"), row.get("version"),
                   row.get("architecture"), row.get("sha256"))
            if any(not isinstance(value, str) or not value for value in key):
                raise ValueError("selected closure contains an incomplete package identity")
            identities.add(key)
    if not identities:
        raise ValueError("selected closures contain no packages")
    return sorted(identities)


def baseline_modes(path: Path) -> dict[str, int]:
    result = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 2 or len(parts[0]) != 4 or not parts[0].isdigit():
            raise ValueError(f"invalid baseline row {number}")
        mode, target = int(parts[0], 8), parts[1]
        normalized = PurePosixPath(target)
        if (not normalized.is_absolute() or ".." in normalized.parts
                or normalized.as_posix() != target or target in result):
            raise ValueError(f"unsafe or duplicate baseline path on row {number}")
        result[target] = mode
    return result


def validate_conflict_coverage(conflicts: list[dict], baseline: set[str], policy: set[str]) -> dict:
    observed = {row["path"] for row in conflicts if row["path"] not in baseline}
    differences = {"missing": sorted(observed - policy), "stale": sorted(policy - observed)}
    if observed != policy:
        raise ValueError(f"source conflict policy coverage mismatch: missing={differences['missing']}, stale={differences['stale']}")
    return {"source_conflict_paths": len(conflicts), "baseline_paths": len(baseline),
            "baseline_conflict_paths": len(conflicts) - len(observed),
            "excluded_conflict_paths": len(observed), **differences}


def find_file_conflicts(file_claims_by_path: dict[str, list[dict]]) -> list[dict]:
    """Return shared payload paths whose type, metadata, target, or bytes differ."""
    result = []
    for path, claims in sorted(file_claims_by_path.items()):
        signatures = {(claim["kind"], claim["mode"], claim["uid"], claim["gid"],
                       claim["linkname"], claim["content_sha256"]) for claim in claims}
        if len(signatures) > 1:
            result.append({"path": path, "claims": sorted(claims, key=lambda row:
                (row["source"], row["name"], row["version"], row["architecture"]))})
    return result


def scan(selected: dict, config: dict, scratch: Path) -> dict:
    CANARY.fetch = lambda url: fetch_with_bounded_retry(BASE_FETCH, url)
    identities = selected_identities(selected)
    indexes = {}
    proofs = {}
    for source in sorted({key[0] for key in identities}):
        source_config = config["sources"].get(source)
        if source_config is None:
            raise ValueError(f"selected source is not configured: {source}")
        records, proof = CANARY.source_packages(source, source_config, "x86_64", ROOT / "config")
        indexes[source] = records
        proofs[source] = {key: proof[key] for key in
                          ("key_fingerprint", "inrelease_sha256", "index_sha256", "index_url")}

    claims_by_path: dict[str, list[dict]] = {}
    file_claims_by_path: dict[str, list[dict]] = {}
    total_bytes = 0
    with tempfile.TemporaryDirectory(prefix="x86-source-dir-scan-", dir=scratch) as temp:
        temp_root = Path(temp)
        for source, name, version, arch, digest in identities:
            record = next((row for row in indexes[source]
                           if row.get("Package") == name and row.get("Version") == version
                           and row.get("Architecture") == arch and row.get("SHA256") == digest), None)
            if record is None:
                raise ValueError(f"exact package identity absent from signed index: {source}/{name}/{version}")
            data = CANARY.fetch(f"{config['sources'][source]['base_url'].rstrip('/')}/{record['Filename']}")
            if hashlib.sha256(data).hexdigest() != digest or len(data) != int(record["Size"]):
                raise ValueError(f"signed DEB digest or size mismatch: {source}/{name}")
            total_bytes += len(data)
            deb = temp_root / "selected.deb"
            deb.write_bytes(data)
            tar_path = temp_root / "data.tar"
            with tar_path.open("wb") as output:
                subprocess.run(["dpkg-deb", "--fsys-tarfile", str(deb)],
                               stdout=output, stderr=subprocess.PIPE, check=True)
            with tarfile.open(tar_path, mode="r:") as archive:
                for member in archive:
                    relative = member.name
                    while relative.startswith("./"):
                        relative = relative[2:]
                    relative = relative.rstrip("/")
                    path = PurePosixPath("/" + relative).as_posix()
                    normalized = PurePosixPath(path)
                    if ".." in normalized.parts or normalized.as_posix() != path:
                        raise ValueError(f"unsafe path in signed DEB: {source}/{name}: {path}")
                    if path != PREFIX and not path.startswith(PREFIX + "/"):
                        continue
                    source_identity = {"source": source, "name": name, "version": version,
                                       "architecture": arch, "deb_sha256": digest}
                    if member.isdir():
                        claims_by_path.setdefault(path, []).append({
                            **source_identity, "source_tar_mode": f"{member.mode & 0o7777:04o}",
                        })
                        continue
                    if member.isfile():
                        payload = archive.extractfile(member)
                        if payload is None:
                            raise ValueError(f"cannot read signed DEB file payload: {source}/{name}: {path}")
                        content_sha256 = hashlib.sha256(payload.read()).hexdigest()
                        kind, linkname = "file", None
                    elif member.issym():
                        content_sha256, kind, linkname = None, "symlink", member.linkname
                    elif member.islnk():
                        content_sha256, kind, linkname = None, "hardlink", member.linkname
                    else:
                        content_sha256, kind, linkname = None, f"special:{member.type!r}", member.linkname
                    file_claims_by_path.setdefault(path, []).append({
                        **source_identity, "kind": kind, "mode": f"{member.mode & 0o7777:04o}",
                        "uid": member.uid, "gid": member.gid, "linkname": linkname,
                        "content_sha256": content_sha256,
                    })
            deb.unlink()
            tar_path.unlink()

    conflicts = []
    for path, claims in sorted(claims_by_path.items()):
        modes = sorted({claim["source_tar_mode"] for claim in claims})
        if len(modes) > 1:
            conflicts.append({"path": path, "modes": modes,
                              "claims": sorted(claims, key=lambda row:
                                  (row["source"], row["name"], row["version"], row["architecture"]))})
    file_conflicts = find_file_conflicts(file_claims_by_path)
    return {"schema": 1, "arch": "x86_64", "selected_unique_identity_count": len(identities),
            "verified_deb_count": len(identities), "verified_deb_bytes": total_bytes,
            "source_proofs": proofs, "conflicts": conflicts,
            "non_directory_payload_conflicts": file_conflicts,
            "non_directory_shared_path_count": sum(len(claims) > 1 for claims in file_claims_by_path.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selected-closures", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--active-policy", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    selected = json.loads(args.selected_closures.read_text())
    config = json.loads(args.sources.read_text())
    active = json.loads(args.active_policy.read_text())
    report = scan(selected, config, args.out.resolve().parent)
    baseline = set(baseline_modes(args.baseline))
    active_paths = {row["path"] for row in active.get("paths", [])}
    try:
        coverage = validate_conflict_coverage(report["conflicts"], baseline, active_paths)
    except ValueError as error:
        observed = {row["path"] for row in report["conflicts"] if row["path"] not in baseline}
        report["coverage"] = {"missing": sorted(observed - active_paths),
                              "stale": sorted(active_paths - observed)}
        report["coverage_error"] = str(error)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        raise
    report["coverage"] = coverage
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"verified_debs": report["verified_deb_count"],
                      "verified_deb_bytes": report["verified_deb_bytes"],
                      "shared_non_directory_paths": report["non_directory_shared_path_count"],
                      "non_directory_payload_conflicts": len(report["non_directory_payload_conflicts"]),
                      **coverage}, sort_keys=True))
    if report["non_directory_payload_conflicts"]:
        raise ValueError("selected signed DEB closures contain non-identical shared file paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
