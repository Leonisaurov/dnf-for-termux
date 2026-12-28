#!/usr/bin/env python3
"""Fail closed when locally staged project RPMs do not match package recipes."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from resolve_project_stack import STACK, StackError, package_recipe


class VerificationError(RuntimeError):
    pass


def verify(stack_dir: Path, recipes: Path, arch: str, stack: tuple[str, ...] = STACK) -> None:
    for name in stack:
        matches = sorted(stack_dir.glob(f"{name}-*.rpm"))
        valid: list[Path] = []
        version, release = package_recipe(recipes / name / "build.sh")
        if len(matches) != 1:
            raise VerificationError(
                f"expected exactly one staged RPM for {name}, found {len(matches)}"
            )
        for rpm_path in matches:
            result = subprocess.run(
                ["rpm", "-qp", "--qf", "%{NAME}|%{VERSION}|%{RELEASE}|%{ARCH}", str(rpm_path)],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode:
                raise VerificationError(f"cannot inspect staged RPM {rpm_path}: {result.stderr.strip()}")
            if result.stdout == f"{name}|{version}|{release}|{arch}":
                valid.append(rpm_path)
        if len(valid) != 1:
            identities = []
            for rpm_path in matches:
                result = subprocess.run(
                    ["rpm", "-qp", "--qf", "%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}", str(rpm_path)],
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                )
                identities.append(result.stdout.strip() if result.returncode == 0 else rpm_path.name)
            raise VerificationError(
                f"staged {name} RPM must match recipe {name}-{version}-{release}.{arch}; found {identities}"
            )
        print(f"Verified {name}-{version}-{release}.{arch}: {valid[0].name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack-dir", type=Path, required=True)
    parser.add_argument("--recipes", type=Path, default=Path("packages"))
    parser.add_argument("--arch", default="aarch64")
    parser.add_argument("--stack", nargs="+", default=STACK)
    args = parser.parse_args()
    try:
        verify(args.stack_dir, args.recipes, args.arch, tuple(args.stack))
    except (OSError, StackError, VerificationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
