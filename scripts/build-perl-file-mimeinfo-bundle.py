#!/usr/bin/env python3
"""Build a checksum-pinned, offline Perl module bundle RPM for Termux."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath


PREFIX = "/data/data/com.termux/files/usr"
CONFIG = Path(__file__).resolve().parents[1] / "config/perl-file-mimeinfo-bundle.json"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def fail(message: str) -> None:
    raise SystemExit(message)


def read_config(path: Path) -> dict:
    config = json.loads(path.read_text())
    if config.get("schema") != 1 or config.get("rpm_name") != "perl-file-mimeinfo-bundle":
        fail("unexpected Perl module bundle config identity")
    if config.get("license") != "Perl_5":
        fail("bundle license must match the upstream META.json Perl 5 declarations")
    if not re.fullmatch(r"\d+\.\d+\.\d+", config.get("termux_perl_version", "")):
        fail("the Termux Perl site directory version must be a pinned X.Y.Z value")
    sources = config.get("sources")
    if not isinstance(sources, list) or not sources:
        fail("module source pin list is empty")
    seen = set()
    for source in sources:
        parsed = urllib.parse.urlsplit(source.get("url", ""))
        expected_name = f"{source.get('distribution')}-{source.get('version')}.tar.gz"
        if (parsed.scheme != "https" or parsed.hostname != "cpan.metacpan.org"
                or parsed.query or parsed.fragment or PurePosixPath(parsed.path).name != expected_name):
            fail(f"source URL is outside the pinned CPAN release form: {source.get('url')!r}")
        if not SHA256_RE.fullmatch(source.get("sha256", "")):
            fail(f"invalid SHA256 pin for {source.get('distribution')}")
        if source.get("license") != "perl_5":
            fail(f"unqualified license for {source.get('distribution')}")
        identity = (source["distribution"], source["version"])
        if identity in seen:
            fail(f"duplicate module source identity: {identity}")
        seen.add(identity)
    return config


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_source(source: dict, destination: Path) -> dict:
    request = urllib.request.Request(
        source["url"], headers={"User-Agent": "dnf-for-termux-cpan-qualification/1"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        final = urllib.parse.urlsplit(response.geturl())
        if final.scheme != "https" or final.hostname != "cpan.metacpan.org":
            fail(f"CPAN redirected outside its pinned host: {response.geturl()}")
        payload = response.read()
    actual = sha256(payload)
    if actual != source["sha256"]:
        fail(f"{source['distribution']} source SHA256 mismatch: {actual}")
    destination.write_bytes(payload)
    return {**source, "bytes": len(payload), "verified_sha256": actual}


def extract_source(archive: Path, source: dict, destination: Path) -> Path:
    expected_root = f"{source['distribution']}-{source['version']}"
    root = destination / expected_root
    root.mkdir(parents=True)
    with tarfile.open(archive, mode="r:gz") as package:
        for member in package.getmembers():
            rel = PurePosixPath(member.name)
            if (rel.is_absolute() or ".." in rel.parts or not rel.parts
                    or rel.parts[0] != expected_root or member.issym() or member.islnk()):
                fail(f"unsafe CPAN archive member in {source['distribution']}: {member.name}")
            target = destination.joinpath(*rel.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = package.extractfile(member)
                if stream is None:
                    fail(f"cannot read CPAN archive member {member.name}")
                target.write_bytes(stream.read())
                target.chmod(member.mode & 0o777)
            else:
                fail(f"unsupported CPAN archive member type in {source['distribution']}: {member.name}")
    metadata_path = root / "META.json"
    if not metadata_path.is_file():
        fail(f"{source['distribution']} archive lacks META.json")
    metadata = json.loads(metadata_path.read_text())
    if metadata.get("name") != source["distribution"] or str(metadata.get("version")) != source["version"]:
        fail(f"{source['distribution']} extracted META.json identity mismatch")
    if "perl_5" not in metadata.get("license", []):
        fail(f"{source['distribution']} META.json license differs from pin")
    lib = root / "lib"
    if not lib.is_dir():
        fail(f"{source['distribution']} archive lacks lib/")
    return root


def validate_runtime_closure(config: dict, roots: list[Path]) -> dict:
    bundled = set()
    for root in roots:
        for module in (root / "lib").rglob("*.pm"):
            relative = module.relative_to(root / "lib").with_suffix("")
            bundled.add("::".join(relative.parts))
    core = set(config.get("perl_core_modules", []))
    if not core:
        fail("the Perl core module allowlist is empty")
    unresolved = []
    for root in roots:
        meta = json.loads((root / "META.json").read_text())
        requirements = meta.get("prereqs", {}).get("runtime", {}).get("requires", {})
        for module in requirements:
            if module == "perl" or module in bundled or module in core:
                continue
            unresolved.append(f"{meta.get('name')} requires {module}")
    if unresolved:
        fail("unresolved runtime module prerequisites: " + "; ".join(sorted(unresolved)))
    return {"bundled_modules": sorted(bundled), "perl_core_modules": sorted(core)}


def build(config: dict, work: Path, output: Path) -> Path:
    source_root = work / "sources"
    source_root.mkdir(parents=True, exist_ok=True)
    pins = []
    roots = []
    for source in config["sources"]:
        archive = work / f"{source['distribution']}-{source['version']}.tar.gz"
        pins.append(fetch_source(source, archive))
        roots.append(extract_source(archive, source, source_root))
    closure = validate_runtime_closure(config, roots)

    stage = work / "stage"
    site_relative = f"lib/perl5/site_perl/{config['termux_perl_version']}"
    site = stage / PREFIX.lstrip("/") / site_relative
    site.mkdir(parents=True)
    file_records: dict[str, Path] = {}
    for root in roots:
        for file in sorted((root / "lib").rglob("*")):
            if not file.is_file():
                continue
            rel = file.relative_to(root / "lib")
            key = rel.as_posix()
            if key in file_records:
                fail(f"two source distributions provide the same Perl file: {key}")
            file_records[key] = file
            target = site / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
    if not file_records:
        fail("no Perl module files were assembled")

    provenance = {
        "schema": 1,
        "package": f"{config['rpm_name']}-{config['rpm_version']}-{config['rpm_release']}.noarch",
        "license": config["license"],
        "requires": config["requires"],
        "termux_perl_version": config["termux_perl_version"],
        "runtime_module_closure": closure,
        "sources": pins,
        "installed_module_files": [f"{PREFIX}/{site_relative}/{path}" for path in sorted(file_records)],
    }
    provenance_path = work / "perl-file-mimeinfo-bundle-source-provenance.json"
    provenance_path.write_text(json.dumps(provenance, sort_keys=True, indent=2) + "\n")
    filelist = work / "bundle-files.list"
    filelist.write_text("\n".join(provenance["installed_module_files"]) + "\n")
    top = work / "rpmbuild"
    for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (top / directory).mkdir(parents=True, exist_ok=True)
    staged_sources = top / "SOURCES" / "stage"
    shutil.copytree(stage, staged_sources)
    shutil.copy2(provenance_path, top / "SOURCES" / provenance_path.name)
    spec = work / "perl-file-mimeinfo-bundle.spec"
    spec.write_text(
        "\n".join([
            f"Name: {config['rpm_name']}",
            f"Version: {config['rpm_version']}",
            f"Release: {config['rpm_release']}",
            "Summary: Offline File::MimeInfo and pinned Perl module dependencies",
            f"License: {config['license']}",
            "BuildArch: noarch",
            "AutoReqProv: no",
            "Provides: perl(File::MimeInfo) = 0.37",
            "Provides: perl(File::BaseDir) = 0.09",
            "Provides: perl(File::DesktopEntry) = 0.23",
            "Provides: perl(Encode::Locale) = 1.05",
            "Provides: perl(IPC::System::Simple) = 1.30",
            "Provides: perl(URI::Escape) = 5.40",
            "Provides: perl(MIME::Base32) = 1.303",
            f"Requires: perl >= {config['termux_perl_version']}",
            "",
            "%description",
            "Pure Perl modules from individually SHA256-pinned CPAN distributions.",
            "No network action is performed when installed.",
            "",
            "%prep",
            "",
            "%build",
            "",
            "%install",
            f"mkdir -p %{{buildroot}}{PREFIX}/{site_relative}",
            f"cp -a %{{_sourcedir}}/stage{PREFIX}/{site_relative}/. %{{buildroot}}{PREFIX}/{site_relative}/",
            f"install -D -m 0644 %{{_sourcedir}}/{provenance_path.name} %{{buildroot}}{PREFIX}/share/doc/{config['rpm_name']}/source-provenance.json",
            "",
            "%files -f " + str(filelist),
            "%defattr(-,root,root)",
            f"{PREFIX}/share/doc/{config['rpm_name']}/source-provenance.json",
            "",
        ]) + "\n"
    )
    subprocess.run(
        ["rpmbuild", "-bb", "--define", f"_topdir {top}", "--define", f"_sourcedir {top / 'SOURCES'}", str(spec)],
        check=True,
    )
    candidates = list((top / "RPMS" / "noarch").glob(f"{config['rpm_name']}-*.rpm"))
    if len(candidates) != 1:
        fail(f"expected one noarch bundle RPM, got {len(candidates)}")
    output.mkdir(parents=True, exist_ok=True)
    result = output / candidates[0].name
    shutil.copy2(candidates[0], result)
    shutil.copy2(provenance_path, output / provenance_path.name)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = read_config(args.config)
    args.work.mkdir(parents=True, exist_ok=True)
    package = build(config, args.work, args.output)
    print(f"BUILT {package}")
    print(f"SHA256 {sha256(package.read_bytes())}")


if __name__ == "__main__":
    main()
