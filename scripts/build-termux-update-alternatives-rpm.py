#!/usr/bin/env python3
"""Build a source-bound capability RPM for Termux's base alternatives helper.

The pinned Termux Runtime already owns the helper files outside RPM's database.
This package verifies that base capability at install time and records it for
DNF without taking ownership of or deleting those files on history undo.
Callers must authenticate the DEBs through the signed APT index first.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APT = importlib.machinery.SourceFileLoader(
    "termux_apt_converter", str(ROOT / "scripts/termux-apt-to-rpm.py")
).load_module()
PREFIX = APT.TERMUX_PREFIX
PAYLOAD_FILES = (
    f"{PREFIX}/bin/update-alternatives",
    f"{PREFIX}/etc/alternatives/README",
    f"{PREFIX}/share/doc/dpkg/copyright",
    f"{PREFIX}/share/man/man1/update-alternatives.1.gz",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build(source: Path, expected_sha256: str, expected_version: str,
          licenses_source: Path, licenses_sha256: str, licenses_version: str,
          arch: str, output: Path, work: Path) -> Path:
    if sha256(source) != expected_sha256:
        raise ValueError("dpkg DEB SHA-256 does not match the signed-index pin")
    if sha256(licenses_source) != licenses_sha256:
        raise ValueError("termux-licenses DEB SHA-256 does not match the signed-index pin")
    fields = APT.parse_deb822(APT.run(["dpkg-deb", "--field", str(source)], capture=True))[0]
    if (fields.get("Package"), fields.get("Version"), fields.get("Architecture")) != (
        "dpkg", expected_version, arch
    ):
        raise ValueError("dpkg DEB control fields do not match signed-index identity")
    license_fields = APT.parse_deb822(
        APT.run(["dpkg-deb", "--field", str(licenses_source)], capture=True)
    )[0]
    if (license_fields.get("Package"), license_fields.get("Version"),
            license_fields.get("Architecture")) != ("termux-licenses", licenses_version, "all"):
        raise ValueError("license DEB control fields do not match signed-index identity")

    work.mkdir(parents=True, exist_ok=True)
    extracted = work / "dpkg-payload"
    shutil.rmtree(extracted, ignore_errors=True)
    extracted.mkdir()
    APT.run(["dpkg-deb", "--extract", str(source), str(extracted)])
    license_extract = work / "license-payload"
    shutil.rmtree(license_extract, ignore_errors=True)
    license_extract.mkdir()
    APT.run(["dpkg-deb", "--extract", str(licenses_source), str(license_extract)])
    licensed_path = license_extract / f"{PREFIX.lstrip('/')}/share/LICENSES/GPL-2.0.txt"
    if not licensed_path.is_file() or licensed_path.is_symlink():
        raise ValueError("signed termux-licenses DEB lacks the required GPL-2.0 text")
    dpkg_license_link = extracted / f"{PREFIX.lstrip('/')}/share/doc/dpkg/copyright"
    if not dpkg_license_link.is_symlink() or os.readlink(dpkg_license_link) != "../../LICENSES/GPL-2.0.txt":
        raise ValueError("signed dpkg DEB copyright symlink changed")
    # Keep the copyright symlink from dpkg; the separately converted,
    # dependency-installed termux-licenses RPM owns its target and license.
    for absolute in PAYLOAD_FILES:
        relative = absolute.lstrip("/")
        candidate = extracted / relative
        if not candidate.is_symlink() and not candidate.is_file():
            raise ValueError(f"verified source inputs do not provide expected file: {absolute}")
    if os.readlink(dpkg_license_link) != "../../LICENSES/GPL-2.0.txt":
        raise ValueError("copyright symlink does not target the required GPL text")
    # This utility is a native Bionic executable from the signed Termux DEB.
    elf = subprocess.run(["readelf", "-l", str(extracted / PAYLOAD_FILES[0].lstrip("/"))],
                         text=True, capture_output=True, check=True).stdout
    if "/system/bin/linker64" not in elf:
        raise ValueError("update-alternatives is not a Termux Bionic ELF")

    helper_sha256 = sha256(extracted / PAYLOAD_FILES[0].lstrip("/"))
    marker_path = f"{PREFIX}/share/doc/termux-update-alternatives/README"
    marker = work / "capability-README"
    marker.write_text(
        "This RPM records the verified Termux base update-alternatives capability.\n"
        f"Source dpkg version: {expected_version}\n"
        f"Source dpkg DEB SHA-256: {expected_sha256}\n"
        f"Base helper SHA-256: {helper_sha256}\n"
        "The base helper and its runtime dependencies remain base-owned.\n"
    )
    version, release = APT.rpm_version(expected_version)[1:]
    spec = work / "termux-update-alternatives.spec"
    spec.write_text(f'''Name: termux-update-alternatives
Version: {version}
Release: {release}.1
Summary: Source-bound capability for Termux base update-alternatives
License: GPL-2.0-only
URL: https://github.com/termux/termux-packages
BuildArch: {arch}
AutoReqProv: no
%global __os_install_post %{{nil}}
Provides: libmd
Provides: termux-licenses

%description
This source-bound capability marker verifies the exact Termux base
update-alternatives utility and its libmd and license runtime files. The base
Termux Runtime already owns those files outside the RPM database; this RPM
does not claim or remove them.

%pre -p /system/bin/sh
set -eu
helper='{PREFIX}/bin/update-alternatives'
test -x "$helper" || {{ echo 'Termux base update-alternatives is missing' >&2; exit 1; }}
actual=$(sha256sum "$helper" | cut -d' ' -f1)
test "$actual" = '{helper_sha256}' || {{ echo 'Termux base update-alternatives hash mismatch' >&2; exit 1; }}
test -e '{PREFIX}/lib/libmd.so.0' || {{ echo 'Termux base libmd is missing' >&2; exit 1; }}
test -e '{PREFIX}/share/LICENSES/GPL-2.0.txt' || {{ echo 'Termux base GPL-2.0 text is missing' >&2; exit 1; }}

%prep

%build

%install
install -D -m 0644 {shlex.quote(str(marker))} %{{buildroot}}{marker_path}

%files
%defattr(-,root,root)
{marker_path}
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
    provenance = {
        "package": "termux-update-alternatives",
        "architecture": arch,
        "dpkg_source": {"package": "dpkg", "version": expected_version,
                        "sha256": expected_sha256},
        "license_source": {"package": "termux-licenses", "version": licenses_version,
                           "sha256": licenses_sha256},
        "rpm_payload_paths": [marker_path],
        "verified_base_runtime_paths": list(PAYLOAD_FILES),
        "base_runtime_helper_sha256": helper_sha256,
        "marker_sha256": sha256(marker),
        "payload_sha256": {
            absolute: sha256(extracted / absolute.lstrip("/"))
            for absolute in PAYLOAD_FILES if not (extracted / absolute.lstrip("/")).is_symlink()
        },
        "payload_symlinks": {
            absolute: os.readlink(extracted / absolute.lstrip("/"))
            for absolute in PAYLOAD_FILES if (extracted / absolute.lstrip("/")).is_symlink()
        },
    }
    destination.with_suffix(destination.suffix + ".provenance.json").write_text(
        json.dumps(provenance, sort_keys=True, indent=2) + "\n"
    )
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-deb", type=Path, required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--licenses-deb", type=Path, required=True)
    parser.add_argument("--licenses-sha256", required=True)
    parser.add_argument("--licenses-version", required=True)
    parser.add_argument("--arch", choices=("aarch64", "x86_64"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.source_deb, args.expected_sha256, args.expected_version,
                args.licenses_deb, args.licenses_sha256, args.licenses_version,
                args.arch, args.output, args.work))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
