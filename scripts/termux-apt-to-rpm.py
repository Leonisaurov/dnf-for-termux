#!/usr/bin/env python3
"""Convert signed official Termux APT packages into RPM packages."""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import gzip
import hashlib
import json
import os
from pathlib import Path
from pathlib import PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
from typing import Iterable


APT_BASE_URL = os.environ.get(
    "APT_BASE_URL", "https://packages-cf.termux.dev/apt/termux-main"
).rstrip("/")
APT_DISTRIBUTION = "stable"
APT_COMPONENT = "main"
TERMUX_RELEASE_FINGERPRINT = "CC72CF8BA7DBFA0182877D045A897D96E57CF20C"
TERMUX_PREFIX = "/data/data/com.termux/files/usr"
BOOTSTRAP_OWNED_DIRECTORIES = (
    Path(__file__).resolve().parents[1] / "config/termux-bootstrap-owned-directories.txt"
)
BOOTSTRAP_OWNED_DIRECTORIES_SHA256 = "df2bd6fbe890c9aaaef8f321d5575262939f88d5410196ceb19835034c6686d5"
BOOTSTRAP_TARGET_POLICY = (
    Path(__file__).resolve().parents[1] / "config/termux-bootstrap-target-policy.json"
)
BOOTSTRAP_TARGET_POLICY_SHA256 = "256f269cf8b62645aaccf93abd3d7f65c2f33a09d25eecb09f263df4e0baa515"
PACKAGE_NAME = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
RELATION_NAME = re.compile(r"^[a-z0-9][a-z0-9+_.-]*$")
SPEC_VERSION = re.compile(r"^[A-Za-z0-9._+~^]+$")
DEPENDENCY_PATTERN = re.compile(
    r"^([a-z0-9][a-z0-9+_.-]*)(?::[a-z0-9-]+)?"
    r"(?:\s*\((<<|<=|=|>=|>>)\s*([^()]*)\))?"
    r"(?:\s+\[[^]]+\])?(?:\s+<[^>]+>)?$"
)
RELATION_QUALIFIER = re.compile(r"^\s*[a-z0-9][a-z0-9+_.-]*:([a-z0-9-]+)(?=\s|\(|\[|<|$)")
RPM_OPERATORS = {"<<": "<", "<=": "<=", "=": "=", ">=": ">=", ">>": ">"}
DPKG_COMPARE_PACKAGES = {"nodejs", "nodejs-lts", "openjdk-17", "openjdk-21"}
DPKG_ARCH_PACKAGES = {
    "ndk-multilib", "swift-runtime-aarch64", "swift-runtime-arm", "swift-runtime-x86-64"
}
DPKG_COMPARE_PATTERN = re.compile(
    r'dpkg\s+--compare-versions\s+("[^"\n]+"|\S+)\s+'
    r'(lt|le|eq|ge|gt)\s+("[^"\n]+"|\S+)'
)
RPM_COMPARE_FUNCTION = '''\
termux_rpm_compare_versions() {
  termux_candidate="$1"
  termux_operator="$2"
  termux_required="$3"
  if [ "$termux_candidate" = "$termux_required" ]; then
    case "$termux_operator" in
      lt|gt) return 1 ;;
      le|eq|ge) return 0 ;;
      *) return 2 ;;
    esac
  fi
  termux_first="$(printf '%s\\n%s\\n' "$termux_candidate" "$termux_required" | sort -V | head -n 1)"
  case "$termux_operator" in
    lt) [ "$termux_first" = "$termux_candidate" ] ;;
    le) [ "$termux_first" = "$termux_candidate" ] || [ "$termux_candidate" = "$termux_required" ] ;;
    eq) return 1 ;;
    ge) [ "$termux_first" = "$termux_required" ] ;;
    gt) [ "$termux_first" = "$termux_required" ] ;;
    *) return 2 ;;
  esac
}
'''
# The project stack ships a patched libpopt 1.19-4 to fix Termux seccomp
# behavior. Its static subpackage requires the matching upstream 1.19-3;
# express that compatible runtime as the patched project version instead.
DEPENDENCY_COMPATIBILITY = {
    ("libpopt", "=", "1.19-3"): ("libpopt", ">=", "1.19-4"),
}


class ConversionError(RuntimeError):
    pass


def supplemental_rpm_requirements(package_name: str) -> list[str]:
    """Exact conversion-layer requirements not represented by DEB Depends."""
    if package_name == "xdg-utils":
        return ["perl-file-mimeinfo-bundle = 0.37-1"]
    return []


def run(command: list[str], *, capture: bool = False) -> str:
    result = subprocess.run(
        command,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if result.returncode:
        detail = ""
        if capture:
            output = "\n".join(
                part.strip() for part in (result.stderr, result.stdout) if part.strip()
            )
            detail = "\n".join(output.splitlines()[-20:])
        raise ConversionError(f"command failed ({result.returncode}): {shlex.join(command)} {detail}")
    return result.stdout if capture else ""


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.unlink(missing_ok=True)
    mirrors = [url]
    official_hosts = {
        "https://packages-cf.termux.dev": "https://packages.termux.dev",
        "https://packages.termux.dev": "https://packages-cf.termux.dev",
    }
    for host, mirror in official_hosts.items():
        if url.startswith(host + "/"):
            mirrors.append(mirror + url[len(host) :])
            break
    failures: list[str] = []
    try:
        for mirror_url in mirrors:
            partial.unlink(missing_ok=True)
            try:
                run(
                    [
                        "curl",
                        "--fail",
                        "--location",
                        "--silent",
                        "--show-error",
                        "--retry",
                        "5",
                        "--retry-delay",
                        "2",
                        "--retry-connrefused",
                        "--connect-timeout",
                        "30",
                        "--max-time",
                        "1800",
                        "--output",
                        str(partial),
                        mirror_url,
                    ],
                    capture=True,
                )
            except ConversionError as error:
                failures.append(f"{mirror_url}: {error}")
                continue
            partial.replace(target)
            return
        raise ConversionError(
            "download failed from all configured mirrors:\n" + "\n".join(failures)
        )
    finally:
        partial.unlink(missing_ok=True)


def parse_deb822(text: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        record: dict[str, str] = {}
        previous = ""
        for line in paragraph.splitlines():
            if line.startswith((" ", "\t")):
                if previous:
                    record[previous] += "\n" + line[1:]
                continue
            if ": " not in line:
                continue
            key, value = line.split(": ", 1)
            record[key] = value
            previous = key
        if record:
            records.append(record)
    return records


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_index_digest(release: str, relative_path: str) -> tuple[str, int]:
    in_sha256 = False
    for line in release.splitlines():
        if line == "SHA256:":
            in_sha256 = True
            continue
        if in_sha256 and re.match(r"^[A-Z][A-Za-z0-9-]*:$", line):
            break
        if in_sha256:
            parts = line.split()
            if len(parts) == 3 and parts[2] == relative_path:
                return parts[0], int(parts[1])
    raise ConversionError(f"APT Release does not list {relative_path} in SHA256")


def load_packages_index(work: Path, keyring: Path, arch: str) -> dict[str, dict[str, str]]:
    gpg_home = work / "gnupg"
    gpg_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    run(["gpg", "--homedir", str(gpg_home), "--batch", "--import", str(keyring)])
    fingerprints = run(
        ["gpg", "--homedir", str(gpg_home), "--batch", "--with-colons", "--fingerprint"],
        capture=True,
    )
    if TERMUX_RELEASE_FINGERPRINT not in fingerprints:
        raise ConversionError("the Termux APT signing key fingerprint does not match the pinned key")

    distribution_root = f"{APT_BASE_URL}/dists/{APT_DISTRIBUTION}"
    release_path = work / "apt-Release"
    signature_path = work / "apt-Release.gpg"
    index_path = work / "apt-Packages.gz"
    download(f"{distribution_root}/Release", release_path)
    download(f"{distribution_root}/Release.gpg", signature_path)
    verification = run(
        [
            "gpg",
            "--homedir",
            str(gpg_home),
            "--batch",
            "--status-fd",
            "1",
            "--verify",
            str(signature_path),
            str(release_path),
        ],
        capture=True,
    )
    valid_signatures = [
        line.split()[2]
        for line in verification.splitlines()
        if line.startswith("[GNUPG:] VALIDSIG ")
    ]
    if TERMUX_RELEASE_FINGERPRINT not in valid_signatures:
        raise ConversionError("APT Release is not signed by the pinned Termux build key")

    relative_index = f"{APT_COMPONENT}/binary-{arch}/Packages.gz"
    expected_digest, expected_size = release_index_digest(
        release_path.read_text(), relative_index
    )
    download(f"{distribution_root}/{relative_index}", index_path)
    if index_path.stat().st_size != expected_size or sha256(index_path) != expected_digest:
        raise ConversionError("Termux APT Packages.gz does not match its signed Release")

    try:
        index_text = gzip.decompress(index_path.read_bytes()).decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConversionError(f"cannot decode Termux APT Packages.gz: {error}") from error

    packages: dict[str, dict[str, str]] = {}
    for record in parse_deb822(index_text):
        name = record.get("Package", "")
        package_arch = record.get("Architecture", "")
        if not name or package_arch not in {arch, "all"}:
            continue
        record["_repo_base"] = APT_BASE_URL
        previous = packages.get(name)
        if previous is None:
            packages[name] = record
            continue
        if debian_version_matches(record["Version"], ">>", previous["Version"]):
            packages[name] = record
            continue
        if not debian_version_matches(previous["Version"], "=", record["Version"]):
            continue
        if record["Architecture"] == arch and previous["Architecture"] == "all":
            packages[name] = record
        elif record["Architecture"] == previous["Architecture"] and record["SHA256"] != previous["SHA256"]:
            raise ConversionError(
                f"APT Packages index has ambiguous copies of {name} {record['Version']}"
            )
    if not packages:
        raise ConversionError("verified Termux APT Packages index contains no target packages")
    return packages


def split_relation(value: str, delimiter: str) -> list[str]:
    groups: list[str] = []
    depth = 0
    start = 0
    for position, character in enumerate(value):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                raise ConversionError(f"unbalanced package relation: {value}")
        elif character == delimiter and depth == 0:
            groups.append(value[start:position].strip())
            start = position + 1
    if depth:
        raise ConversionError(f"unbalanced package relation: {value}")
    groups.append(value[start:].strip())
    return [group for group in groups if group]


def parse_atom(value: str) -> tuple[str, str, str] | None:
    match = DEPENDENCY_PATTERN.fullmatch(value.strip())
    if not match:
        return None
    name, operator, version = match.groups()
    return name, operator or "", (version or "").strip()


def validate_relation_architecture(value: str, arch: str) -> None:
    """Reject Debian qualifiers whose cross-architecture semantics are unmodeled."""
    match = RELATION_QUALIFIER.match(value)
    if not match:
        return
    qualifier = match.group(1)
    if qualifier == "any":
        raise ConversionError(
            f"cannot represent Debian :any dependency without Multi-Arch validation: {value}"
        )
    aliases = {
        "aarch64": {"aarch64", "arm64"},
        "x86_64": {"x86_64", "amd64"},
    }.get(arch)
    if qualifier != "native" and (aliases is None or qualifier not in aliases):
        raise ConversionError(
            f"Debian architecture qualifier {qualifier!r} is not validated for {arch}: {value}"
        )


def relation_applies(value: str, arch: str) -> bool:
    if re.search(r"\s+<[^>]+>", value):
        raise ConversionError(f"Debian build-profile relation is unsupported: {value}")
    match = re.search(r"\s+\[([^]]+)\]", value)
    if not match:
        return True
    restrictions = match.group(1).split()
    for item in restrictions:
        architecture = item[1:] if item.startswith("!") else item
        if re.search(r"(?:^|-)any(?:-|$)", architecture):
            raise ConversionError(f"Debian wildcard architecture restriction is unsupported: {value}")
    aliases = {arch}
    aliases.update({"arm64"} if arch == "aarch64" else set())
    aliases.update({"amd64"} if arch == "x86_64" else set())
    included = [item for item in restrictions if not item.startswith("!")]
    excluded = {item[1:] for item in restrictions if item.startswith("!")}
    if included and not any(item in aliases for item in included):
        return False
    return not any(item in aliases for item in excluded)


def debian_version_matches(candidate: str, operator: str, required: str) -> bool:
    if not operator:
        return True
    dpkg_operator = {"<<": "lt", "<=": "le", "=": "eq", ">=": "ge", ">>": "gt"}[operator]
    result = subprocess.run(
        ["dpkg", "--compare-versions", candidate, dpkg_operator, required],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode not in (0, 1):
        raise ConversionError(f"dpkg cannot compare Debian versions {candidate!r} and {required!r}")
    return result.returncode == 0


def provides_candidates(
    packages: dict[str, dict[str, str]], requested: str, operator: str, version: str,
    arch: str,
) -> list[str]:
    candidates = []
    for name, package in packages.items():
        for item in split_relation(package.get("Provides", ""), ","):
            provides = parse_atom(item)
            if not provides or provides[0] != requested:
                continue
            validate_relation_architecture(item, arch)
            _, provided_operator, provided_version = provides
            if operator and (provided_operator != "=" or not provided_version):
                continue
            if operator and not debian_version_matches(provided_version, operator, version):
                continue
            candidates.append(name)
            break
    return candidates


def candidates_for_atom(
    packages: dict[str, dict[str, str]], atom: tuple[str, str, str], arch: str
) -> list[str]:
    name, operator, version = atom
    exact = packages.get(name)
    exact_satisfies = exact and debian_version_matches(exact["Version"], operator, version)
    if exact_satisfies:
        return [name]
    # Versioned Debian Provides constrains the virtual version declared in the
    # Provides field, not the concrete provider package's own Version.
    return provides_candidates(packages, name, operator, version, arch)


def resolve_closure(
    packages: dict[str, dict[str, str]], seeds: Iterable[str]
) -> dict[str, dict[str, str]]:
    selected: dict[str, dict[str, str]] = {}
    pending = list(dict.fromkeys(seeds))
    while pending:
        name = pending.pop(0)
        if name in selected:
            continue
        package = packages.get(name)
        if package is None:
            raise ConversionError(f"bootstrap seed is absent from official APT main: {name}")
        selected[name] = package
        for field in ("Pre-Depends", "Depends"):
            for group in split_relation(package.get(field, ""), ","):
                alternatives = split_relation(group, "|")
                choices: list[str] = []
                parse_errors = []
                applicable = False
                for alternative in alternatives:
                    if not relation_applies(alternative, "aarch64"):
                        continue
                    applicable = True
                    validate_relation_architecture(alternative, "aarch64")
                    atom = parse_atom(alternative)
                    if atom is None:
                        parse_errors.append(alternative)
                        continue
                    choices.extend(candidates_for_atom(packages, atom, "aarch64"))
                if parse_errors:
                    raise ConversionError(
                        f"cannot parse {field} of {name}: {'; '.join(parse_errors)}"
                    )
                if not applicable:
                    continue
                if not choices:
                    raise ConversionError(f"cannot resolve {field} of {name}: {group}")
                pending.append(choices[0])
    return selected


def write_selection(
    work: Path, packages: dict[str, dict[str, str]], selected: dict[str, dict[str, str]]
) -> None:
    work.mkdir(parents=True, exist_ok=True)
    ordered = [selected[name] for name in sorted(selected)]
    (work / "selection.json").write_text(json.dumps(ordered, indent=2) + "\n")
    with (work / "manifest.txt").open("w") as manifest, (work / "pkg-table.txt").open("w") as table:
        for package in ordered:
            name = package["Package"]
            version = package["Version"]
            filename = package["Filename"]
            checksum = package["SHA256"]
            manifest.write(f"{name}|{version}|{filename}|{checksum}|termux-apt-main\n")
            table.write(f"{name}\t{filename}\t{checksum}\n")


def resolve_command(args: argparse.Namespace) -> None:
    work = Path(args.work).resolve()
    packages = load_packages_index(work, Path(args.keyring).resolve(), args.arch)
    if args.all_packages:
        selected = packages
    else:
        seeds = [
            line.strip()
            for line in Path(args.seeds).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not seeds:
            raise ConversionError("the APT bootstrap seed list is empty")
        selected = resolve_closure(packages, seeds)
    write_selection(work, packages, selected)
    estimated_bytes = sum(int(package.get("Size", 0)) for package in selected.values())
    scope = "all" if args.all_packages else "bootstrap"
    print(
        f"Selected {len(selected)} official Termux APT packages ({scope}; "
        f"{estimated_bytes / (1024 ** 3):.2f} GiB of .deb files)"
    )


def safe_relative_path(filename: str) -> str:
    path = Path(filename)
    if path.is_absolute() or ".." in path.parts or not filename.startswith("pool/"):
        raise ConversionError(f"unsafe path in APT metadata: {filename}")
    return filename


def download_packages(work: Path, workers: int) -> list[Path]:
    selection_path = work / "selection.json"
    if not selection_path.is_file():
        raise ConversionError("run the resolve command before downloading packages")
    packages = json.loads(selection_path.read_text())
    deb_dir = work / "debs"

    def fetch(package: dict[str, str]) -> Path:
        filename = safe_relative_path(package["Filename"])
        target = deb_dir / filename
        if target.is_file() and sha256(target) == package["SHA256"]:
            return target
        target.unlink(missing_ok=True)
        download(f"{package['_repo_base']}/{filename}", target)
        if sha256(target) != package["SHA256"]:
            target.unlink(missing_ok=True)
            raise ConversionError(f"SHA256 does not match signed APT metadata for {filename}")
        return target

    deb_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    downloaded: dict[str, Path] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(fetch, package): package for package in packages}
        for future in concurrent.futures.as_completed(futures):
            package = futures[future]
            try:
                downloaded[package["Package"]] = future.result()
            except Exception as error:
                failures.append(f"{package['Package']}: {error}")
    if failures:
        raise ConversionError("failed to download official APT packages:\n" + "\n".join(failures))
    return [downloaded[package["Package"]] for package in packages]


def download_and_convert_selected(
    work: Path, output: Path, arch: str, workers: int
) -> None:
    selection_path = work / "selection.json"
    if not selection_path.is_file():
        raise ConversionError("run the resolve command before converting packages")
    packages = json.loads(selection_path.read_text())
    deb_dir = work / "debs"
    deb_dir.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)

    def fetch_convert(package: dict[str, str]) -> tuple[Path, bool, dict[str, str] | None]:
        filename = safe_relative_path(package["Filename"])
        deb = deb_dir / filename
        if not deb.is_file() or sha256(deb) != package["SHA256"]:
            deb.unlink(missing_ok=True)
            download(f"{package['_repo_base']}/{filename}", deb)
        if sha256(deb) != package["SHA256"]:
            deb.unlink(missing_ok=True)
            raise ConversionError(
                f"SHA256 does not match signed APT metadata for {filename}"
            )
        try:
            return convert_one(package, deb_dir, output, work, arch)
        finally:
            deb.unlink(missing_ok=True)

    failures: list[str] = []
    converted = 0
    cached_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(fetch_convert, package): package for package in packages
        }
        for future in concurrent.futures.as_completed(futures):
            package = futures[future]
            try:
                rpm, was_cached, previous_marker = future.result()
                if previous_marker:
                    old_filename = previous_marker.get("rpm_filename", "")
                    if old_filename and old_filename != rpm.name and Path(old_filename).name == old_filename:
                        (output / old_filename).unlink(missing_ok=True)
                if was_cached:
                    cached_count += 1
                else:
                    converted += 1
                print(f"{package['Package']}: {rpm.name}{' (cached)' if was_cached else ''}")
            except Exception as error:
                failures.append(f"{package['Package']}: {error}")
    failures.sort()
    error_report = work / "conversion-errors.txt"
    if failures:
        error_report.write_text("\n".join(failures) + "\n")
        raise ConversionError("RPM conversion failed:\n" + "\n".join(failures))
    error_report.unlink(missing_ok=True)
    if converted + cached_count != len(packages):
        raise ConversionError(
            f"processed {converted + cached_count} RPMs for {len(packages)} official APT packages"
        )
    print(
        f"Finished {len(packages)} packages: {converted} converted, "
        f"{cached_count} reused from prior runs"
    )


def default_workers() -> int:
    return max(1, min(4, os.cpu_count() or 1))


def parse_workers(value: str) -> int:
    try:
        workers = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("jobs must be an integer") from error
    if workers < 1 or workers > 32:
        raise argparse.ArgumentTypeError("jobs must be between 1 and 32")
    return workers


def rpm_version(debian_version: str) -> tuple[str, str, str]:
    epoch = "0"
    version = debian_version
    if ":" in version:
        epoch, version = version.split(":", 1)
        if not epoch.isdigit():
            raise ConversionError(f"invalid Debian epoch: {debian_version}")
    if "-" in version:
        upstream, release = version.rsplit("-", 1)
    else:
        upstream, release = version, "0"
    # Debian permits hyphens inside upstream versions; RPM uses the first
    # hyphen to separate Release. RPM's caret preserves the common ordering:
    # after the base version and before its next dotted version.
    upstream = upstream.replace("-", "^")
    if not upstream or not release or not SPEC_VERSION.fullmatch(upstream) or not SPEC_VERSION.fullmatch(release):
        raise ConversionError(f"Debian version cannot be represented as RPM EVR: {debian_version}")
    return epoch, upstream, release


def rpm_relation(atom: tuple[str, str, str]) -> str:
    name, operator, version = atom
    if not RELATION_NAME.fullmatch(name):
        raise ConversionError(f"invalid RPM dependency name: {name}")
    if not operator:
        return name
    epoch, upstream, release = rpm_version(version)
    evr = f"{epoch}:{upstream}-{release}" if epoch != "0" else f"{upstream}-{release}"
    return f"{name} {RPM_OPERATORS[operator]} {evr}"


def rpm_relation_groups(value: str, field_name: str, arch: str) -> list[str]:
    rendered = []
    for group in split_relation(value, ","):
        atoms = []
        for alternative in split_relation(group, "|"):
            if not relation_applies(alternative, arch):
                continue
            validate_relation_architecture(alternative, arch)
            atom = parse_atom(alternative)
            if atom is None:
                raise ConversionError(f"cannot represent {field_name} relation: {alternative}")
            if (
                field_name in {"Pre-Depends", "Depends"}
                and os.environ.get("TERMUX_RPM_PROJECT_STACK_COMPAT") == "1"
            ):
                atom = DEPENDENCY_COMPATIBILITY.get(atom, atom)
            atoms.append(rpm_relation(atom))
        if not atoms:
            continue
        if len(atoms) == 1:
            rendered.append(atoms[0])
        else:
            rendered.append("(" + " or ".join(atoms) + ")")
    return rendered


def rpm_control_relations(control: dict[str, str], arch: str) -> list[tuple[str, str]]:
    """Render only Debian relations with a conservative RPM interpretation."""
    rendered: list[tuple[str, str]] = []
    for field, rpm_field in (("Provides", "Provides:"), ("Conflicts", "Conflicts:"),
                             ("Breaks", "Conflicts:")):
        for relation in rpm_relation_groups(control.get(field, ""), field, arch):
            rendered.append((rpm_field, relation))
    applicable_replaces = [
        relation for relation in split_relation(control.get("Replaces", ""), ",")
        if relation_applies(relation, arch)
    ]
    if applicable_replaces:
        # Debian Replaces grants file-ownership/overwrite behavior. RPM
        # Obsoletes schedules package removal, which is not equivalent and
        # could silently remove an installed package during DNF transactions.
        raise ConversionError(
            "Debian Replaces cannot be represented safely as RPM Obsoletes"
        )
    return rendered


def spec_text(value: str) -> str:
    return value.replace("%", "%%").replace("\n", " ").replace("\r", " ").strip()


def parse_conffiles(control_dir: Path) -> set[str]:
    conffiles_path = control_dir / "conffiles"
    if not conffiles_path.exists():
        return set()
    paths = set()
    prefix = "data/data/com.termux/files/usr"
    for line in conffiles_path.read_text().splitlines():
        value = line.strip()
        if not value:
            continue
        value = value.rstrip(",").strip()
        while value.startswith("./"):
            value = value[2:]
        value = value.lstrip("/")
        if ".." in Path(value).parts or not value.startswith(prefix + "/"):
            raise ConversionError(f"conffile is outside Termux PREFIX: {line.strip()}")
        paths.add(value)
    return paths


def rpm_file_token(path: str, known_paths: set[str] | None = None) -> str:
    if '"' in path:
        pattern = path.replace('"', '?')
        matches = (
            sorted(candidate for candidate in known_paths if fnmatch.fnmatchcase(candidate, pattern))
            if known_paths is not None
            else []
        )
        if matches != [path]:
            raise ConversionError(f"cannot safely encode a filename containing a quote: {path!r}")
        path = pattern
    escaped = path.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def has_elf_payload(payload: Path) -> bool:
    for path in payload.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as source:
            if source.read(4) == b"\x7fELF":
                return True
    return False


def package_paths(payload: Path, conffiles: set[str], package_name: str, arch: str) -> list[str]:
    bootstrap_owned = bootstrap_owned_directories(arch)
    shared_baseline = bootstrap_shared_directories(arch)
    coinstall_directory_exclusions = set(coinstall_directory_policy_identity(arch)["paths"])
    if not (payload / "data").exists():
        marker = f"{TERMUX_PREFIX}/lib/.termux-rpm-meta-{package_name}"
        return ["%ghost " + rpm_file_token(marker)]
    paths = []
    for root, directories, files in os.walk(payload, followlinks=False):
        current = Path(root)
        real_directories = []
        for name in sorted(directories):
            path = current / name
            relative = path.relative_to(payload).as_posix()
            if path.is_symlink():
                paths.append((relative, "symlink"))
            else:
                paths.append((relative, "directory"))
                real_directories.append(name)
        directories[:] = real_directories
        for name in sorted(files):
            path = current / name
            relative = path.relative_to(payload).as_posix()
            if path.is_file() or path.is_symlink():
                paths.append((relative, "file"))
            else:
                raise ConversionError(f"unsupported special file in Debian package: {relative}")

    rpm_paths = []
    termux_prefix = "data/data/com.termux/files/usr"
    prefix_ancestors = set(Path(termux_prefix).parents)
    known_paths = {"/" + relative for relative, _ in paths}
    for relative, kind in sorted(paths):
        if kind == "directory" and Path(relative) in prefix_ancestors:
            continue
        if relative != termux_prefix and not relative.startswith(termux_prefix + "/"):
            raise ConversionError(f"Debian package installs outside Termux PREFIX: {relative}")
        if any(character in relative for character in "\n\r"):
            raise ConversionError(f"RPM file manifest cannot represent newline path: {relative}")
        absolute = "/" + relative
        if kind == "directory" and (absolute in bootstrap_owned or absolute in shared_baseline
                                     or absolute in coinstall_directory_exclusions):
            continue
        quoted = rpm_file_token(absolute, known_paths)
        if kind == "directory":
            rpm_paths.append("%dir " + quoted)
        elif kind == "file" and relative in conffiles:
            rpm_paths.append("%config(noreplace) " + quoted)
        else:
            rpm_paths.append(quoted)
    return rpm_paths


def coinstall_directory_policy_identity(arch: str) -> dict:
    """Return a validated lane-scoped directory omission policy and its cache identity."""
    environment_key = "TERMUX_X86_COINSTALL_DIRECTORY_POLICY"
    configured = os.environ.get(environment_key)
    if not configured:
        return {"sha256": "none", "paths": []}
    if arch != "x86_64":
        raise ConversionError("coinstall directory policy is only valid for x86_64")
    policy_path = Path(configured)
    if policy_path.is_symlink() or not policy_path.is_file():
        raise ConversionError("coinstall directory policy file is missing or unsafe")
    try:
        policy = json.loads(policy_path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ConversionError(f"cannot read coinstall directory policy: {error}") from error
    if policy.get("schema") != 1 or policy.get("architecture") != arch:
        raise ConversionError("coinstall directory policy schema or architecture mismatch")
    paths = []
    for row in policy.get("paths", []):
        path = row.get("path") if isinstance(row, dict) else None
        normalized = PurePosixPath(path) if isinstance(path, str) else None
        claims = row.get("claims", []) if isinstance(row, dict) else []
        modes = {claim.get("source_tar_mode") for claim in claims if isinstance(claim, dict)}
        if (normalized is None or not normalized.is_absolute() or ".." in normalized.parts
                or normalized.as_posix() != path or len(claims) < 2 or len(modes) < 2):
            raise ConversionError("coinstall directory policy has an unsafe or non-conflicting path")
        paths.append(path)
    if len(paths) != len(set(paths)):
        raise ConversionError("coinstall directory policy contains duplicate paths")
    return {"sha256": sha256(policy_path), "paths": sorted(paths)}


def coinstall_directory_preflight_paths(payload: Path, arch: str) -> list[str]:
    """Return policy directories whose descendants this package will install.

    Directory entries omitted from RPM metadata avoid mode/erase damage to a
    shared parent, but RPM otherwise follows an existing symlink while writing
    child payloads. Add a package %pre guard for every affected path component.
    The guard is runtime-specific and only applies when this package actually
    carries a descendant below a policy path.
    """
    configured = coinstall_directory_policy_identity(arch)["paths"]
    guarded = []
    for shared_path in configured:
        target = payload.joinpath(*PurePosixPath(shared_path.lstrip("/")).parts)
        if target.exists() or target.is_symlink():
            guarded.append(shared_path)
    return guarded


def coinstall_directory_preflight_body(paths: list[str]) -> str:
    """Build a shell %pre check rejecting symlink/non-directory path parents."""
    checks = []
    for shared_path in sorted(set(paths)):
        relative = PurePosixPath(shared_path).relative_to(PurePosixPath(TERMUX_PREFIX))
        current = PurePosixPath(TERMUX_PREFIX)
        for component in relative.parts:
            current /= component
            value = shlex.quote(current.as_posix())
            checks.extend([
                f'if [ -L {value} ]; then echo "refusing symlink directory component: {value}" >&2; exit 1; fi',
                f'if [ -e {value} ] && [ ! -d {value} ]; then echo "refusing non-directory component: {value}" >&2; exit 1; fi',
            ])
    return "\n".join(checks)


def scriptlet_parts(
    package_name: str, control_dir: Path, filename: str
) -> tuple[str, str] | None:
    script_path = control_dir / filename
    if not script_path.is_file():
        return None
    source = script_path.read_text()
    lines = source.splitlines()
    interpreter = lines[0][2:].strip() if lines and lines[0].startswith("#!") else "/bin/sh"
    try:
        interpreter_parts = shlex.split(interpreter)
    except ValueError as error:
        raise ConversionError(
            f"unsupported maintainer script interpreter in {filename}: {interpreter}"
        ) from error
    direct_shells = {
        "/bin/sh": "sh",
        "/bin/bash": "bash",
        f"{TERMUX_PREFIX}/bin/sh": "sh",
        f"{TERMUX_PREFIX}/bin/bash": "bash",
    }
    env_paths = {"/bin/env", "/usr/bin/env", f"{TERMUX_PREFIX}/bin/env"}
    if len(interpreter_parts) == 1 and interpreter_parts[0] in direct_shells:
        shell = direct_shells[interpreter_parts[0]]
    elif (
        len(interpreter_parts) == 2
        and interpreter_parts[0] in env_paths
        and interpreter_parts[1] in {"sh", "bash"}
    ):
        shell = interpreter_parts[1]
    else:
        raise ConversionError(f"unsupported maintainer script interpreter in {filename}: {interpreter}")
    body = "\n".join(lines[1:] if lines and lines[0].startswith("#!") else lines)
    if package_name == "xdg-utils" and filename == "postinst":
        # The Termux DEB postinst calls CPAN to install File::MimeInfo at
        # transaction time. In a package-manager conversion, express that
        # dependency in RPM metadata and verify the already-installed module
        # without launching a network-capable installer. Keep the exact source
        # match fail-closed so unrelated CPAN behavior is never rewritten.
        cpan_install = re.compile(r"(?m)^([ \t]*)cpan -Ti File::MimeInfo[ \t]*$")
        body, cpan_count = cpan_install.subn(
            rf'\1"{TERMUX_PREFIX}/bin/perl" -MFile::MimeInfo -e "exit 0"', body
        )
        if cpan_count != 1:
            raise ConversionError(
                "xdg-utils postinst no longer matches the pinned File::MimeInfo bootstrap"
            )
    if package_name == "python" and filename == "postinst":
        lines = body.splitlines()
        condition = next(
            (
                index
                for index, line in enumerate(lines)
                if line.startswith("if [[ -f")
                and "/var/lib/dpkg/info/python-pip.list" in line
            ),
            None,
        )
        if condition is None:
            raise ConversionError("python postinst no longer matches the known APT-to-RPM translation")
        lines[condition] = (
            f'if [[ -f "{TERMUX_PREFIX}/bin/pip" ]] && ! rpm -q --quiet python-pip; then'
        )
        body = "\n".join(lines)
    if package_name in DPKG_COMPARE_PACKAGES:
        body, compare_count = DPKG_COMPARE_PATTERN.subn(
            r"termux_rpm_compare_versions \1 \2 \3", body
        )
        if compare_count:
            body = RPM_COMPARE_FUNCTION + body
    if package_name == "proot-distro" and filename == "postinst":
        body, notice_count = re.subn(
            r'(?m)^\[ "\$1" = "configure" \] && \[ -n "\$2" \] && '
            r'dpkg --compare-versions "\$2" lt "5\.0\.0" && msg\s*$',
            "# Omit the Debian-only old-version notice; RPM does not pass the previous EVR.",
            body,
        )
        if notice_count != 1:
            raise ConversionError("proot-distro postinst no longer matches its known RPM translation")
    if package_name == "dbus" and filename == "postinst":
        # Termux's generated DEB script initializes machine-id with a bare
        # dbus-uuidgen command. RPM invokes this script under /system/bin/sh,
        # whose PATH is not guaranteed to contain Termux PREFIX/bin. Match
        # the exact upstream generated command and use its package-owned path;
        # fail closed if upstream changes the scriptlet semantics.
        dbus_uuidgen = re.compile(
            rf"(?m)^dbus-uuidgen > {re.escape(TERMUX_PREFIX)}/var/lib/dbus/machine-id$"
        )
        body, dbus_count = dbus_uuidgen.subn(
            f'"{TERMUX_PREFIX}/bin/dbus-uuidgen" > '
            f'"{TERMUX_PREFIX}/var/lib/dbus/machine-id"',
            body,
        )
        if dbus_count != 1:
            raise ConversionError("dbus postinst no longer matches the known Termux scriptlet")
    if package_name == "netcat-openbsd" and filename in {"postinst", "prerm"}:
        # Termux generates this scriptlet with an absolute existence check but
        # invokes the command by its bare name. RPM runs scriptlets with a
        # system PATH, so use the same package-prefix binary that the guard
        # checked. The provider is staged separately from the signed dpkg DEB
        # as the real update-alternatives implementation, not as a no-op shim.
        alternatives_call = re.compile(r"(?m)^(    )update-alternatives(?=[ \t])")
        body, alternatives_count = alternatives_call.subn(
            rf'\1"{TERMUX_PREFIX}/bin/update-alternatives"', body
        )
        if alternatives_count != 1:
            raise ConversionError(
                f"{filename} no longer has the known Termux netcat alternatives invocation"
            )
    if package_name in DPKG_ARCH_PACKAGES:
        body = body.replace("dpkg --print-architecture", "printf '%s\\n' aarch64")
    if re.search(r"\b(?:dpkg(?:-trigger|-maintscript-helper)?)\s+(?:--|[A-Za-z])", body):
        raise ConversionError(f"{filename} depends on dpkg-specific behavior and needs a manual RPM equivalent")
    rpm_interpreter = "/system/bin/sh" if shell == "sh" else f"{TERMUX_PREFIX}/bin/bash"
    return rpm_interpreter, body


def add_scriptlet(
    spec: list[str], control_dir: Path, package_name: str,
    filename: str, section: str, phase: str, extra_pre_body: str = ""
) -> None:
    parts = scriptlet_parts(package_name, control_dir, filename)
    if parts is None:
        if phase != "pre" or not extra_pre_body:
            return
        rpm_interpreter, body = "/system/bin/sh", ""
    else:
        rpm_interpreter, body = parts
    if phase == "pre" and extra_pre_body:
        body = extra_pre_body + ("\n" + body if body else "")
    if phase == "pre":
        if package_name in DPKG_COMPARE_PACKAGES and filename == "preinst":
            args = (
                'if [ "$1" -gt 1 ]; then '
                f'old_version="$(rpm -q --qf \'%%{{VERSION}}-%%{{RELEASE}}\' {package_name} 2>/dev/null || true)"; '
                'set -- upgrade "$old_version" ""; '
                'else set -- install ""; fi'
            )
        else:
            args = 'if [ "$1" -gt 1 ]; then set -- upgrade ""; else set -- install; fi'
    elif phase == "post":
        args = 'set -- configure ""'
    elif phase in {"preun", "postun"}:
        args = 'if [ "$1" -eq 0 ]; then set -- remove; else set -- upgrade; fi'
    else:
        raise ConversionError(f"unknown RPM scriptlet phase: {phase}")
    spec.extend([f"%{section} -p {rpm_interpreter}", args, body, ""])


def add_file_triggers(spec: list[str], control_dir: Path, package_name: str) -> None:
    trigger_file = control_dir / "triggers"
    if not trigger_file.is_file():
        return
    paths = []
    for line in trigger_file.read_text().splitlines():
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if fields[0] in {"activate", "activate-noawait"}:
            continue
        if fields[0] not in {"interest", "interest-noawait"} or len(fields) != 2:
            raise ConversionError(
                f"unsupported Debian trigger in {package_name}: {line.strip()}"
            )
        trigger_path = fields[1]
        if not trigger_path.startswith(TERMUX_PREFIX + "/"):
            raise ConversionError(f"Debian trigger is outside Termux PREFIX: {trigger_path}")
        if any(character.isspace() for character in trigger_path):
            raise ConversionError(f"Debian trigger path contains whitespace: {trigger_path}")
        paths.append(trigger_path)
    if not paths:
        return
    parts = scriptlet_parts(package_name, control_dir, "postinst")
    if parts is None:
        raise ConversionError(f"{package_name} declares an APT interest trigger without postinst")
    rpm_interpreter, body = parts
    for trigger_path in sorted(set(paths)):
        for section in ("transfiletriggerin", "transfiletriggerpostun"):
            spec.extend(
                [
                    f"%{section} -p {rpm_interpreter} -- {trigger_path.replace('%', '%%')}",
                    'set -- configure ""',
                    body,
                    "",
                ]
            )


def marker_path(work: Path, package_name: str) -> Path:
    return work / "converted" / f"{package_name}.json"


def read_marker(work: Path, package_name: str) -> dict[str, str] | None:
    path = marker_path(work, package_name)
    try:
        marker = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return marker if isinstance(marker, dict) else None

def conversion_revision(arch: str) -> str:
    """Bind conversion cache entries to code and exact target bootstrap provenance."""
    code = Path(__file__).resolve().read_bytes()
    target_policy = BOOTSTRAP_TARGET_POLICY.read_bytes()
    if hashlib.sha256(target_policy).hexdigest() != BOOTSTRAP_TARGET_POLICY_SHA256:
        raise ConversionError(
            "bootstrap target policy changed without a converter revision update"
        )
    roster_path = bootstrap_owned_directories_path(arch)
    policy = roster_path.read_bytes()
    shared_path = bootstrap_shared_directories_path(arch)
    shared_policy = shared_path.read_bytes() if shared_path else b""
    coinstall_policy = json.dumps(
        coinstall_directory_policy_identity(arch), sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(
        code + b"\0target-arch\0" + arch.encode() + b"\0bootstrap-target-policy\0"
        + target_policy + b"\0bootstrap-owned-directories\0" + policy
        + b"\0bootstrap-shared-directories\0" + shared_policy
        + b"\0coinstall-directory-policy\0" + coinstall_policy
    ).hexdigest()


def bootstrap_shared_directories_path(arch: str) -> Path | None:
    """Return the separately pinned filesystem baseline directory policy, when present."""
    try:
        target = json.loads(BOOTSTRAP_TARGET_POLICY.read_bytes())["targets"][arch]
    except (KeyError, OSError, json.JSONDecodeError, TypeError) as error:
        raise ConversionError(f"no verified bootstrap directory policy for target {arch}") from error
    filename = target.get("shared_directories_file")
    if filename is None:
        return None
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise ConversionError(f"target {arch} names an unsafe shared-directory policy")
    expected = target.get("shared_directories_sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ConversionError(f"target {arch} has an invalid shared-directory policy digest")
    path = BOOTSTRAP_TARGET_POLICY.parent / filename
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ConversionError(f"cannot read bootstrap shared-directory policy: {error}") from error
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ConversionError("bootstrap shared-directory policy changed without a converter revision update")
    return path


def bootstrap_shared_directories(arch: str) -> frozenset[str]:
    """Return exact pre-existing shared paths from the target bootstrap filesystem baseline."""
    path = bootstrap_shared_directories_path(arch)
    if path is None:
        return frozenset()
    return frozenset(bootstrap_shared_directory_modes(arch))


def bootstrap_shared_directory_modes(arch: str) -> dict[str, int]:
    path = bootstrap_shared_directories_path(arch)
    if path is None:
        return {}
    modes = {}
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 2 or not re.fullmatch(r"0[0-7]{3}", fields[0]):
            raise ConversionError(f"invalid shared-directory policy row {number}")
        mode_text, value = fields
        if (value != TERMUX_PREFIX and not value.startswith(TERMUX_PREFIX + "/")) or ".." in Path(value).parts:
            raise ConversionError(f"shared-directory policy contains an unsafe path: {value}")
        if value in modes:
            raise ConversionError(f"duplicate shared-directory policy path: {value}")
        modes[value] = int(mode_text, 8)
    target = json.loads(BOOTSTRAP_TARGET_POLICY.read_text())["targets"][arch]
    if len(modes) != target.get("shared_directory_count"):
        raise ConversionError(f"target {arch} shared-directory count does not match pinned policy")
    return modes


def bootstrap_owned_directories_path(arch: str) -> Path:
    """Return the verified target-specific roster pinned by the policy document."""
    try:
        policy_bytes = BOOTSTRAP_TARGET_POLICY.read_bytes()
    except OSError as error:
        raise ConversionError(f"cannot read bootstrap target policy: {error}") from error
    if hashlib.sha256(policy_bytes).hexdigest() != BOOTSTRAP_TARGET_POLICY_SHA256:
        raise ConversionError(
            "bootstrap target policy changed without a converter revision update"
        )
    try:
        target = json.loads(policy_bytes)["targets"][arch]
    except (KeyError, json.JSONDecodeError, TypeError) as error:
        raise ConversionError(f"no verified bootstrap directory policy for target {arch}") from error
    if not isinstance(target, dict):
        raise ConversionError(f"no verified bootstrap directory policy for target {arch}")
    if target.get("status") != "verified":
        reason = target.get("reason", "bootstrap RPM database provenance is unavailable")
        raise ConversionError(f"target {arch} is unsupported: {reason}")
    filename = target.get("owned_directories_file")
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise ConversionError(f"target {arch} names an unsafe directory roster")
    roster_path = BOOTSTRAP_TARGET_POLICY.parent / filename
    expected_roster = target.get("owned_directories_sha256")
    if not isinstance(expected_roster, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_roster):
        raise ConversionError(f"target {arch} has an invalid directory roster digest")
    if arch == "aarch64" and expected_roster != BOOTSTRAP_OWNED_DIRECTORIES_SHA256:
        raise ConversionError(
            "bootstrap-owned directory policy changed without a converter revision update"
        )
    try:
        raw = roster_path.read_bytes()
    except OSError as error:
        raise ConversionError(f"cannot read bootstrap directory policy: {error}") from error
    if hashlib.sha256(raw).hexdigest() != expected_roster:
        raise ConversionError(
            "bootstrap-owned directory policy changed without a converter revision update"
        )
    return roster_path


def bootstrap_owned_directories(arch: str) -> frozenset[str]:
    """Return paths proven owned by this target's exact bootstrap RPM database."""
    roster_path = bootstrap_owned_directories_path(arch)
    raw = roster_path.read_bytes()
    policy = json.loads(BOOTSTRAP_TARGET_POLICY.read_text())
    target = policy["targets"][arch]
    paths = frozenset(
        line.strip()
        for line in raw.decode("utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    if any(
        (not path.startswith(TERMUX_PREFIX + "/") and path != TERMUX_PREFIX
         and path != "/usr/lib/.build-id" and not path.startswith("/usr/lib/.build-id/"))
        or ".." in Path(path).parts
        for path in paths
    ):
        raise ConversionError("bootstrap directory policy contains an unsafe path")
    if target.get("owned_directory_count") != len(paths):
        raise ConversionError(f"target {arch} bootstrap directory count does not match pinned roster")
    return paths


def cached_rpm(
    package: dict[str, str], output: Path, work: Path, arch: str
) -> tuple[Path | None, dict[str, str] | None]:
    name = package["Package"]
    marker = read_marker(work, name)
    if (
        not marker
        or marker.get("source_sha256") != package["SHA256"]
        or marker.get("converter_revision") != conversion_revision(arch)
    ):
        return None, marker
    filename = marker.get("rpm_filename", "")
    if not filename or Path(filename).name != filename:
        return None, marker
    rpm = output / filename
    if not rpm.is_file() or sha256(rpm) != marker.get("rpm_sha256"):
        return None, marker
    return rpm, marker


def write_marker(
    work: Path, package: dict[str, str], rpm: Path, arch: str
) -> None:
    directory = work / "converted"
    directory.mkdir(parents=True, exist_ok=True)
    target = marker_path(work, package["Package"])
    partial = target.with_suffix(".json.part")
    partial.write_text(
        json.dumps(
            {
                "source_sha256": package["SHA256"],
                "converter_revision": conversion_revision(arch),
                "rpm_filename": rpm.name,
                "rpm_sha256": sha256(rpm),
            },
            indent=2,
        )
        + "\n"
    )
    partial.replace(target)


def write_rpm(package: dict[str, str], deb: Path, output: Path, work: Path, arch: str) -> Path:
    bootstrap_owned_directories(arch)
    name = package["Package"]
    if not PACKAGE_NAME.fullmatch(name):
        raise ConversionError(f"APT package name cannot be represented as RPM: {name}")
    epoch, version, release = rpm_version(package["Version"])
    if package["Architecture"] not in {arch, "all"}:
        raise ConversionError(
            f"package {name} architecture {package['Architecture']} does not match {arch}"
        )
    actual = parse_deb822(run(["dpkg-deb", "--field", str(deb)], capture=True))[0]
    if any(
        actual.get(field) != expected
        for field, expected in (
            ("Package", name),
            ("Version", package["Version"]),
            ("Architecture", package["Architecture"]),
        )
    ):
        raise ConversionError(f"DEB control metadata does not match signed APT index for {name}")

    package_work = work / "convert" / name
    payload = package_work / "payload"
    control_dir = package_work / "control"
    shutil.rmtree(package_work, ignore_errors=True)
    payload.mkdir(parents=True)
    control_dir.mkdir()
    run(["dpkg-deb", "--extract", str(deb), str(payload)])
    run(["dpkg-deb", "--control", str(deb), str(control_dir)])
    control = parse_deb822(
        run(["dpkg-deb", "--field", str(deb)], capture=True)
    )[0]
    summary = spec_text(control.get("Description", name).splitlines()[0])
    description = spec_text(control.get("Description", summary).replace("\n", " "))
    homepage = spec_text(control.get("Homepage", "https://termux.dev/"))
    maintainer = spec_text(control.get("Maintainer", "Termux maintainers"))
    contains_elf = has_elf_payload(payload)
    rpm_arch = "noarch" if package["Architecture"] == "all" and not contains_elf else arch
    filelist_path = package_work / "files.list"
    conffiles = parse_conffiles(control_dir)
    filelist_path.write_text(
        "\n".join(package_paths(payload, conffiles, name, arch)) + "\n"
    )

    spec = [
        f"Name: {name}",
        f"Version: {version}",
        f"Release: {release}",
    ]
    if epoch != "0":
        spec.append(f"Epoch: {epoch}")
    spec.extend(
        [
            f"Summary: {summary or name}",
            "License: see package copyright",
            f"URL: {homepage}",
            f"Packager: {maintainer}",
            f"BuildArch: {rpm_arch}",
            "AutoReqProv: no",
            "%global __os_install_post %{nil}",
        ]
    )
    for field in ("Pre-Depends", "Depends"):
        requirements = rpm_relation_groups(control.get(field, ""), field, arch)
        for requirement in requirements:
            prefix = "Requires(pre):" if field == "Pre-Depends" else "Requires:"
            spec.append(f"{prefix} {requirement}")
    for rpm_field, relation in rpm_control_relations(control, arch):
        spec.append(f"{rpm_field} {relation}")
    if name == "netcat-openbsd":
        spec.append("Requires: termux-update-alternatives")
    for requirement in supplemental_rpm_requirements(name):
        spec.append(f"Requires: {requirement}")
    shared_preflight_paths = coinstall_directory_preflight_paths(payload, arch)
    shared_preflight = coinstall_directory_preflight_body(shared_preflight_paths)
    if shared_preflight:
        spec.append("Requires(pre): termux-bionic-system")
    spec.extend(
        [
            "",
            "%description",
            description or summary or name,
            "",
            "",
            "%prep",
            "",
            "%build",
            "",
            "%install",
            f"mkdir -p %{{buildroot}}{TERMUX_PREFIX}",
            f"cp -a {shlex.quote(str(payload))}/. %{{buildroot}}/",
            "",
            f"%files -f {filelist_path}",
            "%defattr(-,root,root)",
            "",
        ]
    )
    add_scriptlet(spec, control_dir, name, "preinst", "pre", "pre", shared_preflight)
    add_scriptlet(spec, control_dir, name, "postinst", "post", "post")
    add_scriptlet(spec, control_dir, name, "prerm", "preun", "preun")
    add_scriptlet(spec, control_dir, name, "postrm", "postun", "postun")
    add_file_triggers(spec, control_dir, name)

    spec_path = package_work / f"{name}.spec"
    spec_path.write_text("\n".join(spec) + "\n")
    topdir = package_work / "rpmbuild"
    for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (topdir / directory).mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    run(
        [
            "rpmbuild",
            "-bb",
            "--define",
            f"_topdir {topdir}",
            str(spec_path),
        ],
        capture=True,
    )
    rpms = list((topdir / "RPMS").rglob("*.rpm"))
    if len(rpms) != 1:
        raise ConversionError(f"rpmbuild produced {len(rpms)} RPMs for {name}")
    destination = output / rpms[0].name
    shutil.copy2(rpms[0], destination)
    shutil.rmtree(package_work, ignore_errors=True)
    return destination


def convert_one(
    package: dict[str, str], deb_dir: Path, output: Path, work: Path, arch: str
) -> tuple[Path, bool, dict[str, str] | None]:
    name = package["Package"]
    if not PACKAGE_NAME.fullmatch(name):
        raise ConversionError(f"APT package name cannot be represented as RPM: {name}")
    deb = deb_dir / safe_relative_path(package["Filename"])
    if not deb.is_file() or sha256(deb) != package["SHA256"]:
        raise ConversionError(f"official DEB missing or changed after download: {name}")
    cached, previous_marker = cached_rpm(package, output, work, arch)
    if cached:
        return cached, True, previous_marker
    rpm = write_rpm(package, deb, output, work, arch)
    write_marker(work, package, rpm, arch)
    return rpm, False, previous_marker


def convert_selected(work: Path, output: Path, arch: str, workers: int) -> None:
    selection = json.loads((work / "selection.json").read_text())
    deb_dir = work / "debs"
    output.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    converted = 0
    cached_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(convert_one, package, deb_dir, output, work, arch): package
            for package in selection
        }
        for future in concurrent.futures.as_completed(futures):
            package = futures[future]
            try:
                rpm, was_cached, previous_marker = future.result()
                if previous_marker:
                    old_filename = previous_marker.get("rpm_filename", "")
                    if old_filename and old_filename != rpm.name and Path(old_filename).name == old_filename:
                        (output / old_filename).unlink(missing_ok=True)
                if was_cached:
                    cached_count += 1
                else:
                    converted += 1
                print(f"{package['Package']}: {rpm.name}{' (cached)' if was_cached else ''}")
            except Exception as error:
                failures.append(f"{package['Package']}: {error}")
    failures.sort()
    error_report = work / "conversion-errors.txt"
    if failures:
        error_report.write_text("\n".join(failures) + "\n")
        raise ConversionError("RPM conversion failed:\n" + "\n".join(failures))
    error_report.unlink(missing_ok=True)
    if converted + cached_count != len(selection):
        raise ConversionError(
            f"processed {converted + cached_count} RPMs for {len(selection)} official APT packages"
        )
    print(
        f"Finished {len(selection)} packages: {converted} converted, "
        f"{cached_count} reused from prior runs"
    )


def build_command(args: argparse.Namespace) -> None:
    resolve_command(args)
    work = Path(args.work).resolve()
    download_packages(work, args.jobs)
    convert_selected(work, Path(args.out).resolve(), args.arch, args.jobs)


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--arch", default="aarch64", choices=("aarch64",))
    parser.add_argument("--seeds", default="config/termux-apt-seeds.txt")
    parser.add_argument("--keyring", default="config/termux-autobuilds.gpg")
    parser.add_argument("--work", required=True)


def add_jobs_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--jobs", type=parse_workers, default=default_workers())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    resolve_parser = subparsers.add_parser("resolve")
    add_common_arguments(resolve_parser)
    resolve_parser.add_argument(
        "--all-packages",
        action="store_true",
        help="select every package in the verified APT main index instead of resolving the seeds",
    )
    download_parser = subparsers.add_parser("download")
    add_common_arguments(download_parser)
    add_jobs_argument(download_parser)
    convert_parser = subparsers.add_parser("convert")
    convert_parser.add_argument("--arch", default="aarch64", choices=("aarch64",))
    convert_parser.add_argument("--work", required=True)
    convert_parser.add_argument("--out", required=True)
    add_jobs_argument(convert_parser)
    fetch_convert_parser = subparsers.add_parser("fetch-convert")
    fetch_convert_parser.add_argument("--arch", default="aarch64", choices=("aarch64",))
    fetch_convert_parser.add_argument("--work", required=True)
    fetch_convert_parser.add_argument("--out", required=True)
    add_jobs_argument(fetch_convert_parser)
    build_parser = subparsers.add_parser("build")
    add_common_arguments(build_parser)
    build_parser.add_argument(
        "--all-packages",
        action="store_true",
        help="convert every package in the verified APT main index instead of the bootstrap closure",
    )
    add_jobs_argument(build_parser)
    build_parser.add_argument("--out", required=True)
    args = parser.parse_args()
    try:
        if args.command == "resolve":
            resolve_command(args)
        elif args.command == "download":
            download_packages(Path(args.work).resolve(), args.jobs)
        elif args.command == "convert":
            convert_selected(
                Path(args.work).resolve(), Path(args.out).resolve(), args.arch, args.jobs
            )
        elif args.command == "fetch-convert":
            download_and_convert_selected(
                Path(args.work).resolve(), Path(args.out).resolve(), args.arch, args.jobs
            )
        elif args.command == "build":
            build_command(args)
    except (ConversionError, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
