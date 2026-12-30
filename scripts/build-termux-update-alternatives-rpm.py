#!/usr/bin/env python3
"""Build a narrowly split RPM for Termux's real update-alternatives binary.

The payload is copied unchanged from the official, signed Termux `dpkg` DEB.
This deliberately does not package the dpkg executable or its maintainer
scripts. Callers must authenticate the DEB via the signed APT index first and
pass the exact expected SHA-256 and metadata here.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APT = importlib.machinery.SourceFileLoader(
    "termux_apt_converter", str(ROOT / "scripts/termux-apt-to-rpm.py")
).load_module()
PREFIX = APT.TERMUX_PREFIX
PAYLOAD_FILES = (
    f"{PREFIX}/bin/update-alternatives",
    f"{PREFIX}/etc/alternatives/README",
    f"{PREFIX}/share/man/man1/update-alternatives.1.gz",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build(source: Path, expected_sha256: str, expected_version: str,
          arch: str, output: Path, work: Path) -> Path:
    if sha256(source) != expected_sha256:
        raise ValueError("dpkg DEB SHA-256 does not match the signed-index pin")
    fields = APT.parse_deb822(APT.run(["dpkg-deb", "--field", str(source)], capture=True))[0]
    if (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) != (
        "dpkg", expected_version, arch
    ):
        raise ValueError("dpkg DEB control fields do not match signed-index identity")

    work.mkdir(parents=True, exist_ok=True)
    extracted = work / "dpkg-payload"
    shutil.rmtree(extracted, ignore_errors=True)
    extracted.mkdir()
    APT.run(["dpkg-deb", "--extract", str(source), str(extracted)])
    for absolute in PAYLOAD_FILES:
        relative = absolute.lstrip("/")
        candidate = extracted / relative
        if not candidate.is_file() or candidate.is_symlink():
            raise ValueError(f"signed dpkg DEB does not contain expected regular file: {absolute}")
    # This utility is a native Bionic executable from the signed Termux DEB.
    elf = subprocess.run(["readelf", "-l", str(extracted / PAYLOAD_FILES[0].lstrip("/"))],
                         text=True, capture_output=True, check=True).stdout
    if "/system/bin/linker64" not in elf:
        raise ValueError("update-alternatives is not a Termux Bionic ELF")

    version, release = APT.rpm_version(expected_version)[1:]
    spec = work / "termux-update-alternatives.spec"
    file_lines = "\n".join(PAYLOAD_FILES)
    spec.write_text(f'''Name: termux-update-alternatives
Version: {version}
Release: {release}.1
Summary: Termux update-alternatives from the official dpkg package
License: GPL-2.0-or-later
URL: https://github.com/termux/termux-packages
BuildArch: {arch}
AutoReqProv: no
%global __os_install_post %{{nil}}
Requires: libmd

%description
The unmodified Termux update-alternatives utility, split from the official
dpkg package so RPM-managed Termux packages can use real alternatives
registration without installing the dpkg package manager.

%prep

%build

%install
mkdir -p %{{buildroot}}{PREFIX}
cp -a {extracted}/. %{{buildroot}}/

%files
%defattr(-,root,root)
{file_lines}
''')
    top = work / "rpmbuild"
    for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (top / directory).mkdir(parents=True, exist_ok=True)
    APT.run(["rpmbuild", "-bb", "--define", f"_topdir {top}", str(spec)], capture=True)
    found = list((top / "RPMS").rglob("*.rpm"))
    if len(found) != 1:
        raise ValueError(f"rpmbuild produced {len(found)} helper RPMs")
    output.mkdir(parents=True, exist_ok=True)
    destination = output / found[0].name
    shutil.copy2(found[0], destination)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-deb", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.source_deb, args.expected_sha256, args.expected_version,
                args.arch, args.output, args.work))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
