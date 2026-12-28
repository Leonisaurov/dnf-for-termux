# DNF5 fmt ABI integration handoff

This isolated handoff starts from `aa4402f49475200e1aa0ddb07210ef6c44f77082`,
which records the successful signed-package and ARM64 Bionic MicroVM
qualification. It does not modify the default branch, draft PR #13, or any
published RPM/bootstrap assets.

## Integration gate

The qualified compile uses the exact Termux fmt 1:12.2.1 headers and shared
library hashes recorded in `fmt-abi-2026-12-28.md`; the recipe fails before
configuration if either file or the fmt version differs. The DNF5 package
revision is now `2`, yielding the next RPM identity
`dnf5-5.4.2.1-2.aarch64`. The previous incompatible package was
`dnf5-5.4.2.1-1.aarch64`; the previously runtime-qualified package also had
revision 1 and remains evidence for the DNF5 source/runtime behavior.

`resolve-project-stack.py` now compares every published project RPM's version
and release to its local package recipe even when the signed catalog supplies
the selected RPM hash. This makes the weekly `repo-full` path and weekly
bootstrap fail before accepting the old `dnf5-5.4.2.1-1` package with the
revision-2 recipe. Existing RPM hash/catalog signature validation remains
required. The normal `build.yml` and `repo-full.yml` paths remain responsible
for integrated stack refresh and publication after the repository owner
approves those production operations.

The isolated `dnf-integration-handoff` workflow runs focused resolver/ABI
regressions and shell syntax checks with read-only repository permissions. The
separate `dnf-fmt12-package-staging` workflow builds DNF5 with the pinned
Termux NDK/toolchain and fmt inputs on x86, checks for revision 2 and all fmt
imports, then converts and signs the RPM on a native ARM64 staging runner with
a disposable key. Neither workflow
uses production secrets, publishes releases, or launches a MicroVM.

## Runtime evidence wording and signature checks

The runtime harness records sorted installed NEVRA inventories before install
and after history undo and compares those inventories. It does not compare RPM
database file bytes. Database integrity is checked separately during bootstrap
qualification. The harness checks that the pinned repository key is present in
the guest RPM key inventory and tests that appending a byte to the cached
signed `dnf-hello` RPM causes normal `rpm -K` verification to fail. Signature
checking is never disabled.

The successful earlier MicroVM run remains the only runtime execution evidence
for this handoff: Actions run `52253143243`, job `161589609523`, using the
revision-1 package and pinned `proot-termux@0317fa618432d7350f2f2d7a4bc941144cde5643`.
It verified `dnf5 --version`, signed `dnf-hello` installation and execution,
history, undo, and restoration of the installed NEVRA inventory in ARM64
Bionic with SELinux enforcing. It was a MicroVM test, not a physical Android
device test. The revision-2 package needs repository refresh and runtime
qualification before users can receive it; this handoff does not claim a
production release.

## Revision-2 package staging result

Actions run `52261450220` completed both secret-free jobs: build job
`161616080742` and ARM64 staging job `161626664247`. The build verified the
signed APT `fmt` 1:12.2.1 input, pinned Termux packages commit
`29937c5b2c9dd661ed4afd4b378b3efdcb80ade8`, and pinned package-builder image
`sha256:670ab362bcc1d35872370544e2df3d413fb227c9ac15bbb28caa88eb65938dd8`.
It compiled the DNF5 tag whose source archive hash is
`6b3f23275a99c66c4b416d4d312f22da779e90f29c881be73eabfc459fca4fef` and
asserted `pkgver = 5.4.2.1-2`. The pacman package SHA256 is
`3b6aabb4c7a9512f1cc40c7876c4f22c66a24b193bade127a76ce914644a7042`; its
artifact `18037665739` has digest
`sha256:1d427d00908a18fed59fa99a31caf16e9b97ceb1f8dd1fc9b94c58249e65fc78`.

The ABI guard verified all 13 imports from `dnf5`, `libdnf5-cli`, and `libdnf5`
against the pinned fmt 12 provider. Native ARM64 RPM staging produced
`dnf5-5.4.2.1-2.aarch64.rpm`, signed with a newly generated qualification-only
key; `rpm -K` reported `digests signatures OK`. The RPM SHA256 is
`185918fd12da60b22562ab386ac68e16d5be7dc6f89900a770cd21bf61ea366e`; artifact
`18036143325` has digest
`sha256:0538648058d2b4ffa1b39cb7786ef1f8df77df79a2d0ba8bbcadc1320f957c02`.
These are disposable staging artifacts and are not production-signed or
published.

The ARM64 MicroVM was not repeated. The new package is compiled from the same
pinned DNF5 source and fmt/toolchain inputs as the successful runtime
qualification, but this report does not claim byte-identical payloads. Runtime
execution of the exact revision-2 RPM therefore remains unverified.

## Owner follow-up

1. If desired, qualify the exact staged revision-2 RPM in the existing pinned
   MicroVM harness; this is the remaining runtime check for the upgraded NEVRA.
2. Have the owner authorize the `repo-full.yml` stack refresh. Its signed
   catalog must advertise the rebuilt revision-2 RPM before weekly bootstrap
   generation is allowed to proceed.
3. Keep the existing MicroVM evidence attached to the handoff; rerun runtime
   only if the rebuilt payload or execution behavior changes.
