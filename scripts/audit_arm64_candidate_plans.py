#!/usr/bin/env python3
"""Audit bounded ARM64 candidate install plans against an exact signed union.

This is a DNF solver audit, not a package conversion or install. Every input row
must match the authenticated signed manifest and exact RPM bytes before DNF is
asked to solve it. The solver output is retained verbatim per candidate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

try:
    from .dnf5_plan_gate import classify_plan
except ImportError:  # direct execution from the scripts directory
    from dnf5_plan_gate import classify_plan


FIELDS = ("source", "name", "version", "architecture", "deb_sha256",
          "rpm_filename", "rpm_sha256_signed", "rpm_signer_fingerprint",
          "rpm_size_signed")
MISSING_PROVIDER = re.compile(r"nothing provides (.+?) needed by ([^\r\n]+)", re.I)


class AuditError(RuntimeError):
    pass


def identity(row: dict) -> tuple[str, str, str, str, str]:
    return tuple(str(row.get(key, "")) for key in
                 ("source", "name", "version", "architecture", "deb_sha256"))


def load_inputs(tranche: Path, candidates_path: Path) -> tuple[list[dict], dict[tuple, dict]]:
    manifest = json.loads((tranche / "source-manifest-signed.json").read_text())
    rows = manifest.get("packages")
    if (manifest.get("arch") != "aarch64" or manifest.get("artifact_state") != "verified-rpms-exact-union"
            or not isinstance(rows, list) or manifest.get("package_count") != len(rows)):
        raise AuditError("signed source manifest is not a complete aarch64 exact union")
    by_identity = {}
    for row in rows:
        key = identity(row)
        if not all(key) or key in by_identity:
            raise AuditError("signed union contains an incomplete or duplicate source identity")
        by_identity[key] = row
    candidates = []
    seen = set()
    for number, line in enumerate(candidates_path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        key = identity(row)
        if key in seen:
            raise AuditError(f"candidate file duplicates source identity at line {number}")
        seen.add(key)
        signed = by_identity.get(key)
        if signed is None:
            raise AuditError(f"candidate is absent from signed union at line {number}: {key}")
        for field in FIELDS:
            if row.get(field) != signed.get(field):
                raise AuditError(f"candidate {field} differs from signed union at line {number}: {key}")
        job_id = row.get("job_id")
        if not isinstance(job_id, str) or not re.fullmatch(r"job-[0-9]{4}", job_id):
            raise AuditError(f"candidate has unsafe or absent signed job ID at line {number}")
        if Path(row.get("source", "")).name != row.get("source") or Path(row.get("rpm_filename", "")).name != row.get("rpm_filename"):
            raise AuditError(f"candidate has an unsafe source or RPM path at line {number}")
        rpm_path = tranche / f"{job_id}-signed" / row["source"] / row["rpm_filename"]
        if (rpm_path.is_symlink() or not rpm_path.is_file()
                or rpm_path.stat().st_size != row["rpm_size_signed"]
                or hashlib.sha256(rpm_path.read_bytes()).hexdigest() != row["rpm_sha256_signed"]):
            raise AuditError(f"candidate RPM bytes differ from signed identity at line {number}: {rpm_path}")
        candidates.append(row)
    if not candidates:
        raise AuditError("candidate file has no rows")
    return candidates, by_identity


def missing_providers(output: str, package_names: set[str]) -> list[dict]:
    result = []
    for match in MISSING_PROVIDER.finditer(output):
        requirement = match.group(1).strip()
        requiring = match.group(2).strip()
        # Retain the complete expression. Name-only hits in the union are
        # investigative leads; RPM Provides/version metadata must still match.
        atom = re.match(r"([A-Za-z0-9_.+:/()%-]+)", requirement)
        provider_name = atom.group(1) if atom else None
        result.append({
            "requirement": requirement,
            "requiring_package": requiring,
            "provider_name_present_as_exact_package_name_in_signed_union":
                provider_name in package_names if provider_name else False,
            "interpretation": "DNF found no usable provider in enabled authenticated repositories or installed RPMDB",
        })
    return result


def run_audit(tranche: Path, candidates_path: Path, output: Path, runtime: str,
              store: str, repo_ids: str, timeout_seconds: int = 25,
              only_name: str | None = None) -> dict:
    candidates, signed_rows = load_inputs(tranche, candidates_path)
    if only_name is not None:
        candidates = [row for row in candidates if row["name"] == only_name]
        if not candidates:
            raise AuditError(f"no exact signed candidate named {only_name!r}")
    output.mkdir(parents=True, exist_ok=True)
    plans = output / "plans"
    plans.mkdir(exist_ok=True)
    union_names = {row["name"] for row in signed_rows.values()}
    summary = {"scope": "bounded exact candidate set; DNF plans only",
               "arch": "aarch64", "signed_union_records": len(signed_rows),
               "candidate_records": len(candidates), "candidate_source_counts": {},
               "plan_timeout_seconds": timeout_seconds,
               "accepted_install_only": [], "blocked": [], "preinstalled": [], "timeouts": [],
               "missing_provider_observations": []}
    for row in candidates:
        summary["candidate_source_counts"][row["source"]] = summary["candidate_source_counts"].get(row["source"], 0) + 1
    env = os.environ.copy()
    env["TERMUX_RUNTIME_STORE"] = store
    base = [runtime, "run", "--backend", "proot", "--isolated=net", "--",
            "dnf5", "--assumeyes", "--disablerepo=*", f"--enablerepo={repo_ids}"]
    for index, row in enumerate(candidates, 1):
        query = subprocess.run([runtime, "run", "--backend", "proot", "--isolated=net", "--",
                                "rpm", "-q", row["name"]], env=env, text=True,
                               capture_output=True, check=False, timeout=timeout_seconds)
        if query.returncode == 0:
            summary["preinstalled"].append({"name": row["name"], "source": row["source"],
                                            "version": row["version"]})
            continue
        spec = row["rpm_filename"][:-4]
        try:
            result = subprocess.run([*base, "install", "--assumeno", spec], env=env,
                                    text=True, capture_output=True, check=False,
                                    timeout=timeout_seconds)
        except subprocess.TimeoutExpired as error:
            stdout = error.stdout.decode(errors="replace") if isinstance(error.stdout, bytes) else (error.stdout or "")
            stderr = error.stderr.decode(errors="replace") if isinstance(error.stderr, bytes) else (error.stderr or "")
            raw = stdout + stderr + f"\nplan_timeout={timeout_seconds}\n"
            plan_path = plans / f"{index:03d}-{row['name']}.txt"
            plan_path.write_text(raw)
            summary["timeouts"].append({"name": row["name"], "source": row["source"],
                                        "version": row["version"], "plan": plan_path.name})
            continue
        raw = result.stdout + result.stderr
        plan_path = plans / f"{index:03d}-{row['name']}.txt"
        plan_path.write_text(raw)
        decision = classify_plan(raw, result.returncode, package=row["name"], arch="aarch64")
        item = {"name": row["name"], "source": row["source"], "version": row["version"],
                "deb_sha256": row["deb_sha256"], "rpm_sha256_signed": row["rpm_sha256_signed"],
                "plan_exit_status": result.returncode, "plan": plan_path.name,
                "accepted": decision.accepted, "reason": decision.reason}
        if decision.accepted:
            summary["accepted_install_only"].append(item)
        else:
            summary["blocked"].append(item)
            for provider in missing_providers(raw, union_names):
                provider.update({"candidate": row["name"], "candidate_source": row["source"],
                                 "candidate_version": row["version"]})
                summary["missing_provider_observations"].append(provider)
    (output / "provider-plan-audit.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tranche", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument("--repo-ids", required=True)
    parser.add_argument("--timeout-seconds", type=int, default=25)
    parser.add_argument("--only-name")
    args = parser.parse_args()
    try:
        summary = run_audit(args.tranche, args.candidates, args.output, args.runtime,
                            args.store, args.repo_ids, args.timeout_seconds, args.only_name)
    except (AuditError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as error:
        print(f"candidate dependency audit failed: {error}", file=sys.stderr)
        return 1
    compact = {key: summary[key] for key in
                      ("signed_union_records", "candidate_records", "accepted_install_only",
                       "candidate_source_counts", "blocked", "preinstalled", "timeouts",
                       "missing_provider_observations")}
    print(json.dumps(compact, sort_keys=True))
    if args.only_name and not any(row["name"] == args.only_name for row in summary["accepted_install_only"]):
        print(f"required representative candidate {args.only_name!r} lacks a safe exact install-only DNF plan", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
