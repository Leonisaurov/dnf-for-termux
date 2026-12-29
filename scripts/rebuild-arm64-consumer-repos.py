#!/usr/bin/env python3
"""Rebuild and verify source-scoped RPM metadata from exact assembled bytes."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import xml.etree.ElementTree as ET


class RepoError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def local_href(root: Path, href: str) -> Path:
    relative = PurePosixPath(href)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise RepoError(f"unsafe metadata href: {href}")
    path = root.joinpath(*relative.parts)
    if path.is_symlink() or not path.is_file():
        raise RepoError(f"metadata href is missing or unsafe: {href}")
    return path


def parse_metadata(repo: Path, expected_rows: list[dict], *, strict: bool,
                   metadata_root: Path | None = None) -> dict:
    metadata_root = metadata_root or repo
    repomd_path = metadata_root / "repodata/repomd.xml"
    if not repomd_path.is_file() or repomd_path.is_symlink():
        raise RepoError(f"missing or unsafe repomd.xml: {repo}")
    repomd = ET.parse(repomd_path).getroot()
    entries = {}
    data_files = []
    for data in repomd.findall("{*}data"):
        kind = data.attrib.get("type", "")
        location = data.find("{*}location")
        checksum = data.find("{*}checksum")
        size = data.find("{*}size")
        if location is None or checksum is None or size is None:
            raise RepoError(f"incomplete repomd data entry: {kind}")
        href = location.attrib.get("href", "")
        path = local_href(metadata_root, href)
        algorithm = checksum.attrib.get("type", "").lower()
        if algorithm != "sha256":
            raise RepoError(f"unsupported repomd checksum type {algorithm!r}: {href}")
        expected_digest = (checksum.text or "").strip().lower()
        actual_digest = sha256(path)
        expected_size = int((size.text or "0").strip())
        actual_size = path.stat().st_size
        row = {"type": kind, "href": href, "expected_sha256": expected_digest,
               "actual_sha256": actual_digest, "expected_size": expected_size,
               "actual_size": actual_size}
        data_files.append(row)
        if expected_digest != actual_digest or expected_size != actual_size:
            entries[kind] = {**row, "status": "checksum-or-size-mismatch"}
        else:
            entries[kind] = {**row, "status": "ok"}
    primary = entries.get("primary")
    if not primary:
        raise RepoError(f"repomd has no primary metadata: {repo.name}")
    if primary["status"] != "ok":
        if strict:
            raise RepoError(f"primary metadata checksum/size mismatch: {primary['href']}")
        return {"source": repo.name, "repomd_data": data_files,
                "primary_status": primary["status"], "package_count": 0,
                "mismatches": [primary]}

    primary_path = local_href(metadata_root, primary["href"])
    if primary_path.name.endswith(".gz"):
        primary_bytes = gzip.decompress(primary_path.read_bytes())
    else:
        primary_bytes = primary_path.read_bytes()
    primary_root = ET.fromstring(primary_bytes)
    expected = {row["rpm_filename"]: row for row in expected_rows}
    seen = set()
    problems = []
    for package in primary_root.findall("{*}package"):
        location = package.find("{*}location")
        size = package.find("{*}size")
        checksum = package.find("{*}checksum")
        if location is None or size is None or checksum is None:
            raise RepoError(f"incomplete primary package entry in {repo.name}")
        href = location.attrib.get("href", "")
        path = local_href(repo, href)
        filename = PurePosixPath(href).name
        row = expected.get(filename)
        if row is None or filename in seen:
            problems.append({"href": href, "problem": "unexpected-or-duplicate-package"})
            continue
        seen.add(filename)
        checksum_type = checksum.attrib.get("type", "").lower()
        expected_hash = (checksum.text or "").strip().lower()
        actual_hash = sha256(path)
        expected_size = int(size.attrib.get("package", "0"))
        actual_size = path.stat().st_size
        if checksum_type != "sha256" or expected_hash != actual_hash:
            problems.append({"href": href, "problem": "package-checksum-mismatch",
                             "expected_sha256": expected_hash, "actual_sha256": actual_hash})
        if expected_size != actual_size:
            problems.append({"href": href, "problem": "package-size-mismatch",
                             "expected_size": expected_size, "actual_size": actual_size})
        if actual_hash != row.get("rpm_sha256_signed"):
            problems.append({"href": href, "problem": "assembled-manifest-digest-mismatch",
                             "manifest_sha256": row.get("rpm_sha256_signed"),
                             "actual_sha256": actual_hash})
        if actual_size != row.get("rpm_size_signed"):
            problems.append({"href": href, "problem": "assembled-manifest-size-mismatch",
                             "manifest_size": row.get("rpm_size_signed"), "actual_size": actual_size})
    missing = sorted(set(expected) - seen)
    if missing:
        problems.append({"problem": "packages-not-indexed", "filenames": missing})
    mismatch_data = [row for row in data_files if row["actual_sha256"] != row["expected_sha256"]
                     or row["actual_size"] != row["expected_size"]]
    problems.extend({"problem": "repomd-metadata-checksum-or-size-mismatch", **row}
                    for row in mismatch_data)
    result = {"source": repo.name, "repomd_data": data_files,
              "package_count": len(seen), "mismatches": problems,
              "primary_status": "ok" if not problems else "mismatch"}
    if strict and problems:
        raise RepoError(f"metadata does not describe exact assembled RPM bytes for {repo.name}: "
                        + json.dumps(problems[:3], sort_keys=True))
    return result


def run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RepoError(f"command failed ({result.returncode}): {' '.join(command)}\n"
                        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")


def rebuild(args: argparse.Namespace) -> dict:
    root = args.repos_root.resolve()
    manifest_path = args.manifest.resolve()
    manifest = json.loads(manifest_path.read_text())
    packages = manifest.get("packages", [])
    if manifest.get("artifact_state") != "verified-rpms-exact-union":
        raise RepoError("assembled manifest is not the verified exact RPM union")
    by_source: dict[str, list[dict]] = {}
    for row in packages:
        by_source.setdefault(row["source"], []).append(row)
    original = []
    rebuilt = []
    for source, rows in sorted(by_source.items()):
        repo = root / source
        expected_paths = set()
        for row in rows:
            filename = row["rpm_filename"]
            if PurePosixPath(filename).name != filename:
                raise RepoError(f"unsafe RPM filename in assembled manifest: {filename}")
            rpm_path = repo / filename
            if rpm_path.is_symlink() or not rpm_path.is_file():
                raise RepoError(f"assembled RPM is missing or unsafe: {rpm_path}")
            if (sha256(rpm_path) != row.get("rpm_sha256_signed")
                    or rpm_path.stat().st_size != row.get("rpm_size_signed")):
                raise RepoError(f"assembled RPM differs from authoritative manifest: {source}/{filename}")
            expected_paths.add(filename)
        actual_paths = {path.name for path in repo.glob("*.rpm") if path.is_file() and not path.is_symlink()}
        if actual_paths != expected_paths:
            raise RepoError(f"RPM file set differs from assembled manifest for {source}: "
                            f"extra={sorted(actual_paths-expected_paths)} missing={sorted(expected_paths-actual_paths)}")
        original_repo = args.original_repodata_root.resolve() / source
        if (original_repo / "repodata/repomd.xml").is_file():
            try:
                original.append(parse_metadata(repo, rows, strict=False, metadata_root=original_repo))
            except RepoError as error:
                original.append({"source": source, "primary_status": "rejected",
                                 "reason": str(error)})
        old_repomd = repo / "repodata/repomd.xml"
        if old_repomd.exists():
            shutil.rmtree(repo / "repodata")
        run([args.createrepo, "--checksum", "sha256", "--simple-md-filenames",
             "--workers", str(args.workers), str(repo)])
        checked = parse_metadata(repo, rows, strict=True)
        rebuilt.append(checked)
        run(["gpg", "--batch", "--yes", "--armor", "--detach-sign", "--local-user",
             args.signer_fingerprint, "--output", str(repo / "repodata/repomd.xml.asc"),
             str(repo / "repodata/repomd.xml")], env=args.gpg_env)
        run(["gpg", "--batch", "--verify", str(repo / "repodata/repomd.xml.asc"),
             str(repo / "repodata/repomd.xml")], env=args.gpg_env)

    run(["gpg", "--batch", "--yes", "--armor", "--detach-sign", "--local-user",
         args.signer_fingerprint, "--output", str(manifest_path) + ".asc", str(manifest_path)],
        env=args.gpg_env)
    run(["gpg", "--batch", "--verify", str(manifest_path) + ".asc", str(manifest_path)],
        env=args.gpg_env)
    public_key = root.parent / "metadata-fixture-public.gpg"
    exported = subprocess.run(["gpg", "--batch", "--armor", "--export", args.signer_fingerprint],
                              env=args.gpg_env, capture_output=True, check=False)
    if exported.returncode or not exported.stdout:
        raise RepoError("cannot export ephemeral metadata public key")
    public_key.write_bytes(exported.stdout)
    inspected = subprocess.run(["gpg", "--batch", "--with-colons", "--show-keys", str(public_key)],
                               env=args.gpg_env, capture_output=True, text=True, check=False)
    fingerprints = [line.split(":")[9] for line in inspected.stdout.splitlines()
                    if line.startswith("fpr:") and len(line.split(":")) > 9]
    if inspected.returncode or fingerprints != [args.signer_fingerprint]:
        raise RepoError(f"exported metadata key differs from ephemeral signer pin: {fingerprints}")
    report = {"schema": 1, "arch": manifest["arch"],
              "package_count": len(packages), "source_count": len(by_source),
              "metadata_signer_fingerprint": args.signer_fingerprint,
              "original_repodata_audit": original,
              "rebuilt_repodata_validation": rebuilt,
              "metadata_source": "exact assembled RPM bytes and signed authoritative manifest"}
    report_path = root.parent / "consumer-repodata-report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--original-repodata-root", type=Path, required=True)
    parser.add_argument("--signer-fingerprint", required=True)
    parser.add_argument("--gnupghome", type=Path, required=True)
    parser.add_argument("--createrepo", default="createrepo_c")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    args.gpg_env = {**__import__("os").environ, "GNUPGHOME": str(args.gnupghome.resolve())}
    try:
        print(json.dumps(rebuild(args), sort_keys=True))
    except (OSError, KeyError, ValueError, json.JSONDecodeError, RepoError, ET.ParseError) as error:
        print(f"rebuild-arm64-consumer-repos: {error}", file=__import__("sys").stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
