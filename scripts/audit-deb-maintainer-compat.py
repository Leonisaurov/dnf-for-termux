#!/usr/bin/env python3
"""Audit source-bound DEB maintainer scripts and triggers for DNF conversion."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile


COMMANDS = {
    "dpkg-query", "dpkg -L", "dpkg --compare-versions", "dpkg-trigger",
    "update-alternatives", "py3compile", "py3clean", "ldconfig",
    "update-mime-database", "update-desktop-database", "gtk-update-icon-cache",
    "gtk-query-immodules", "glib-compile-schemas", "gdk-pixbuf-query-loaders",
    "dpkg-divert", "dpkg-maintscript-helper", "debconf", "ucf", "cpan", "pip",
}
COMMAND_ALIASES = {
    "debconf": {"debconf", "db_input", "db_go", "db_set", "db_get"},
    "gtk-query-immodules": {"gtk-query-immodules", "gtk-query-immodules-2.0",
                            "gtk-query-immodules-3.0"},
}
SHELL_SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
SHELL_KEYWORDS = {"if", "then", "do", "else", "elif", "!"}

# Static source references are classified conservatively. A class is not a
# claim that every invocation succeeded in a guest; runtime gates remain
# separate evidence.
CLASSIFICATION = {
    "dpkg-query": ("scoped-native-adapter", "Termux py3compile/py3clean patch queries RPM only when no complete dpkg record exists; other use sites need separate review."),
    "dpkg -L": ("unresolved", "No general dpkg file-list command shim; package-specific conversion must reject or translate it."),
    "dpkg --compare-versions": ("scoped-source-rewrite", "Known version comparisons are rewritten to RPM EVR logic only for explicitly matched packages; other calls remain unqualified."),
    "dpkg-trigger": ("unsupported-fail-closed", "Only declarative interest triggers have an RPM file-trigger translation; direct dpkg-trigger calls are not emulated."),
    "update-alternatives": ("scoped-source-bound-provider", "The netcat-openbsd translation calls the verified Termux helper and requires the source-bound termux-update-alternatives provider."),
    "py3compile": ("scoped-native-adapter", "Termux helper is qualified against dpkg and signed RPM inventories in Bionic PRoot."),
    "py3clean": ("scoped-native-adapter", "Termux helper is qualified against dpkg and signed RPM inventories in Bionic PRoot."),
    "ldconfig": ("needs-source-and-runtime-proof", "Do not assume glibc cache semantics or replace it with a no-op."),
    "update-mime-database": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "update-desktop-database": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "gtk-update-icon-cache": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "gtk-query-immodules": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "glib-compile-schemas": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "gdk-pixbuf-query-loaders": ("native-command-runtime-gated", "Requires the signed helper in the resolved closure and a clean scriptlet PATH/order gate."),
    "dpkg-divert": ("unsupported-fail-closed", "No DNF/RPM diversion database translation is implemented."),
    "dpkg-maintscript-helper": ("unsupported-fail-closed", "No general RPM upgrade/erase equivalent is implemented."),
    "debconf": ("unresolved", "Needs package-specific configuration semantics; do not stub successful answers."),
    "ucf": ("unresolved", "Needs package-specific configuration semantics; do not stub file ownership or upgrades."),
    "cpan": ("scoped-source-rewrite", "Exact xdg-utils File::MimeInfo installation is replaced by a verified offline Perl bundle; other CPAN calls remain unresolved."),
    "pip": ("native-command-runtime-gated", "A source script may invoke pip directly; the signed python-pip package and offline scriptlet behavior must be present and verified."),
}

SCRIPT_NAMES = ("preinst", "postinst", "prerm", "postrm", "triggers")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def findings_in(text: str) -> list[dict[str, str]]:
    seen = set()
    for source_line in text.splitlines():
        if not source_line.strip() or source_line.lstrip().startswith("#"):
            continue
        lexer = shlex.shlex(source_line, posix=True, punctuation_chars=";&|()")
        lexer.whitespace_split = True
        lexer.commenters = "#"
        try:
            tokens = list(lexer)
        except ValueError:
            # Malformed shell is not silently interpreted as a positive call.
            continue
        segments = [[]]
        for token in tokens:
            if token in SHELL_SEPARATORS:
                segments.append([])
            else:
                segments[-1].append(token)
        for segment in segments:
            while segment and segment[0] in SHELL_KEYWORDS:
                segment = segment[1:]
            while segment and ("=" in segment[0] and not segment[0].startswith("/")):
                segment = segment[1:]
            if segment and segment[0] in {"env", "sudo"}:
                segment = segment[1:]
                while segment and ("=" in segment[0] and not segment[0].startswith("/")):
                    segment = segment[1:]
            if segment and segment[0] in {"command", "exec"}:
                segment = segment[1:]
                while segment and segment[0].startswith("-"):
                    segment = segment[1:]
            if not segment:
                continue
            basename = segment[0].rsplit("/", 1)[-1]
            for command in COMMANDS:
                first = command.split()[0]
                aliases = COMMAND_ALIASES.get(command, {first})
                if basename not in aliases:
                    continue
                if command == "dpkg -L" and (basename != "dpkg" or len(segment) < 2 or segment[1] != "-L"):
                    continue
                if command == "dpkg --compare-versions" and (
                    basename != "dpkg" or len(segment) < 2 or segment[1] != "--compare-versions"
                ):
                    continue
                seen.add(command)
    findings = []
    for command in sorted(seen):
        classification, note = CLASSIFICATION[command]
        findings.append({"command": command, "classification": classification, "scope": note})
    return findings


def run(args: argparse.Namespace) -> dict:
    manifest = json.loads(args.manifest.read_text())
    if manifest.get("schema") != 1 or not isinstance(manifest.get("packages"), list):
        raise ValueError("unsupported or malformed signed-source manifest")
    if manifest.get("package_count") != len(manifest["packages"]):
        raise ValueError("manifest package_count does not match its package rows")
    verified_sources = manifest.get("verified_sources")
    if not isinstance(verified_sources, dict) or not verified_sources:
        raise ValueError("manifest has no verified source-index identities")
    for source_id, source in verified_sources.items():
        if not isinstance(source_id, str) or not isinstance(source, dict):
            raise ValueError("manifest contains a malformed verified source identity")
        for field in ("inrelease_sha256", "index_sha256", "key_fingerprint"):
            value = source.get(field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"verified source {source_id} lacks {field}")
    package_reports = []
    seen = set()
    deb_by_source_hash = {}
    source_values = {row.get("source") for row in manifest["packages"]}
    if any(not isinstance(source, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", source)
           for source in source_values):
        raise ValueError("manifest contains an invalid source identifier")
    if not source_values.issubset(verified_sources):
        raise ValueError("package rows reference a source absent from verified_sources")
    for source_id in sorted(source_values):
        directory = args.work / "convert" / source_id / "debs"
        rows = {}
        for candidate in sorted(directory.glob("*")):
            if candidate.is_file():
                rows.setdefault(sha256(candidate), candidate)
        deb_by_source_hash[source_id] = rows
    with tempfile.TemporaryDirectory(prefix="dnf-deb-script-audit-") as temporary:
        root = Path(temporary)
        for row in manifest["packages"]:
            required = ("source", "name", "version", "architecture", "deb_sha256")
            if any(not isinstance(row.get(field), str) for field in required):
                raise ValueError(f"manifest package row lacks identity fields: {row!r}")
            if not re.fullmatch(r"[0-9a-f]{64}", row["deb_sha256"]):
                raise ValueError(f"manifest package has an invalid DEB hash: {row['name']}")
            identity = tuple(row[field] for field in required)
            if identity in seen:
                raise ValueError(f"duplicate source identity in manifest: {identity!r}")
            seen.add(identity)
            deb = deb_by_source_hash[row["source"]].get(row["deb_sha256"])
            if deb is None:
                raise ValueError(f"missing or changed source DEB for {row['source']}/{row['name']}")
            control = root / f"{len(package_reports):05d}"
            control.mkdir()
            subprocess.run(["dpkg-deb", "--control", str(deb), str(control)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            field_output = subprocess.run(
                ["dpkg-deb", "--field", str(deb), "Package", "Version", "Architecture"],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ).stdout
            actual = {}
            for line in field_output.splitlines():
                key, separator, value = line.partition(":")
                if separator and key in {"Package", "Version", "Architecture"}:
                    if key in actual:
                        raise ValueError(f"duplicate {key} field in {row['source']}/{row['name']}")
                    actual[key] = value.strip()
            expected = {"Package": row["name"], "Version": row["version"],
                        "Architecture": row["architecture"]}
            if actual != expected:
                raise ValueError(f"DEB control identity mismatch for {row['source']}/{row['name']}: {actual!r}")
            script_reports = []
            for script_name in SCRIPT_NAMES:
                path = control / script_name
                if not path.is_file():
                    continue
                content = path.read_text(errors="replace")
                script_reports.append({
                    "name": script_name,
                    "sha256": sha256(path),
                    "findings": findings_in(content) if script_name != "triggers" else [],
                    "declared_triggers": [line.strip() for line in content.splitlines()
                                           if script_name == "triggers" and line.strip()],
                })
            conffiles_path = control / "conffiles"
            conffiles = [line.strip() for line in conffiles_path.read_text().splitlines() if line.strip()] if conffiles_path.is_file() else []
            package_reports.append({
                "source": row["source"], "name": row["name"], "version": row["version"],
                "architecture": row["architecture"], "deb_sha256": row["deb_sha256"],
                "scripts": script_reports, "conffiles": conffiles,
            })
    occurrences = {}
    for package in package_reports:
        for script in package["scripts"]:
            for finding in script["findings"]:
                occurrence = occurrences.setdefault(finding["command"], {
                    "classification": finding["classification"], "packages": []
                })
                occurrence["packages"].append({
                    "source": package["source"], "name": package["name"],
                    "version": package["version"], "script": script["name"],
                    "deb_sha256": package["deb_sha256"],
                })
    return {
        "schema": 1,
        "scan_type": "shell_executable_position_scan",
        "scope": "exact selected signed-source dependency closure; literal executable-position calls only",
        "limitations": [
            "dynamic command construction, sourced files outside the audited DEB control archives, and indirect helper execution are not inferred",
            "declarative trigger files are recorded separately and are not interpreted as shell",
        ],
        "manifest_sha256": sha256(args.manifest),
        "arch": manifest.get("arch"),
        "manifest_package_count": len(package_reports),
        "verified_sources": verified_sources,
        "command_occurrences": occurrences,
        "packages": package_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = run(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"verified {report['manifest_package_count']} source DEBs; found {len(report['command_occurrences'])} distinct compatibility commands")
        for command, item in sorted(report["command_occurrences"].items()):
            print(f"{command}: {item['classification']} ({len(item['packages'])} package/script occurrences)")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        parser.exit(1, f"maintainer compatibility audit failed closed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
