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
revision 1 and is evidence for the DNF5 source/runtime behavior, not a claim
that revision 2 has already been built.

`resolve-project-stack.py` now compares every published project RPM's version
and release to its local package recipe even when the signed catalog supplies
the selected RPM hash. This makes the weekly `repo-full` path and weekly
bootstrap fail before accepting the old `dnf5-5.4.2.1-1` package with the
revision-2 recipe. Existing RPM hash/catalog signature validation remains
required. The normal `build.yml` and `repo-full.yml` paths remain responsible
for producing and publishing the new package after the repository owner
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
device test. The revision-2 package still needs an actual normal stack build
and repository refresh before users can receive it; this handoff does not
claim a revision-2 build, artifact hash, or production release.

## Owner follow-up

1. Confirm the staged build artifact has `pkgver = 5.4.2.1-2`, the expected RPM
   NEVRA, and fmt imports resolved by the pinned provider.
2. Have the owner authorize the `repo-full.yml` stack refresh. Its signed
   catalog must advertise the rebuilt revision-2 RPM before weekly bootstrap
   generation is allowed to proceed.
3. Keep the existing MicroVM evidence attached to the handoff; rerun runtime
   only if the rebuilt payload or execution behavior changes.
