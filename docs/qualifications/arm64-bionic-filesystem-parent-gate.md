# ARM64 Bionic filesystem parent gate

## Scope and exact inputs

This qualification used the disposable native ARM64 Termux Runtime PRoot
backend, pinned `proot-termux` commit
`0317fa618432d7350f2f2d7a4bc941144cde5643`, and the already qualified
bootstrap wrapper artifact `18112567673` (SHA-256
`cc4f2731acca00a24630e40e4ee5f0c85da10b0e2c73295c6c65fc56c4ff0eac`, inner
bootstrap SHA-256
`48d0b31dc0d37325453c6ca7c76de161c87bbcaffb8d06c9a693d13ba3346388`).
The staged RPM 4.18.1-5 test package came from artifact `18374345198`
(wrapper SHA-256
`ca73e7828575ff5130230d9dec5009c07bb0f1442a41ac3c00c82fee04df1e66`, RPM
SHA-256
`26851e6287475ff64f7cdafe48c40e0fad6b1c3c94a6945b5b46696030664867`).
That locally built RPM remains test-only. The workflow freshly test-signed
disposable synthetic RPMs and repodata; signature checks stayed enabled.

Final run `53285383372`, job `165017451197`, tested branch head
`90714677e123ac9dd2b1f6c2b3a7a5905342bf46`. It uploaded evidence artifact
`18460901823`, SHA-256
`40120de36b6e7bacecf58cdb49e402dd4fea11f369284d66d623f6ec244f2607`.
The CI job is deliberately red because it detected unsafe invalid-parent
transactions. The test script reports and cleans up only those disposable
fixture transactions; it does not repair or claim safe behavior for a real
prefix.

## Observed results

- Two explicitly owned shared-directory packages installed in both orders.
  History undo restored the normalized RPM inventory. An unrelated
  pre-existing sentinel retained its SHA-256, and its parent directory's
  type/mode/uid/gid/inode snapshot matched before and after both transactions.
- A second package claiming the same already-owned payload was rejected. The
  owner payload hash and installed RPM inventory remained unchanged.
- With an initially absent shared directory, installing both owners and
  undoing both returned the normalized RPM inventory and removed that empty
  directory.
- With an existing symlink parent, DNF returned success, installed the RPM,
  and wrote its payload through the link into the target directory. History
  undo removed the payload **and the pre-existing symlink** while returning
  the RPM inventory.
- With an existing regular-file parent, DNF returned success, replaced that
  file with a directory, and installed the payload. History undo removed the
  RPM and **the pre-existing regular file** while returning the RPM inventory.
- Translator checks rejected applicable `Replaces` and
  `Replaces: ... [arm64]` for target `aarch64`; an `amd64`-restricted relation
  was omitted for that target. These are translator checks, not a DNF
  transaction claiming `Obsoletes` behavior.

## Guard boundary

The existing converter guard is driven by
`TERMUX_X86_COINSTALL_DIRECTORY_POLICY`. In
`coinstall_directory_policy_identity`, the converter intentionally rejects
use when the target architecture is not `x86_64`. The ARM64 lane has no
corresponding source-bound shared-directory policy input here. Applying the
x86 policy to ARM64 or adding a blanket all-path guard would exceed the
evidence and could alter legitimate Termux symlink paths. Therefore no
runtime guard was added or claimed for ARM64 in this qualification. A safe
ARM64 guard needs an ARM64 source-derived policy and proof that the real
converter emits its `%pre` checks for the selected package payloads, followed
by the same native transaction test with rejection before any path mutation.

## Coverage limits

The normalized RPM inventory returning to baseline does not establish
filesystem rollback: the symlink and regular-file cases show the contrary.
This is PRoot qualification, not a physical Android or SELinux-enforcing
MicroVM result. It does not qualify a release or the full package catalog.
