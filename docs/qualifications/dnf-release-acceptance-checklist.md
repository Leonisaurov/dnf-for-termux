# DNF release acceptance checklist

This checklist separates qualification evidence from a release decision. Passing
one isolated canary does not authorize production signing or publication.

## Artifact identity and ABI

- [ ] Pin source commit, build recipe, target architecture, toolchain, and all
      input digests.
- [ ] Build DNF5, libdnf5, and libdnf5-cli against the current signed Termux
      dependency set; record their imported and exported ELF symbols.
- [ ] Ensure package NEVRA advances when binary contents change. A reused
      version-release must not hide changed bytes from an installed user.
- [ ] Run the fail-closed bootstrap ELF ABI preflight against the exact staged
      archive and verify the exact archive and RPM SHA-256 values.
- [ ] Confirm RPM database integrity and installed NEVRA inventory before and
      after a disposable rollback transaction.

## Signing and repository metadata

- [ ] Retain the public verification key, exact fingerprint, and key-file
      digest alongside every staged package and repository metadata artifact.
- [ ] Verify RPM and detached repomd signatures from an empty keyring with
      gpgcheck=1, repo_gpgcheck=1, and skip_if_unavailable=0.
- [ ] Record successful cold-key import and a warm-cache query using the same
      cache; reject tampered repomd and an unknown or wrong signer before
      package selection or installation.
- [ ] Keep private keys out of artifacts and logs. Production signing must use
      the authorized production signing path and remain a separate release
      action.

## Runtime and transaction evidence

- [ ] Run the actual DNF entry point on ARM64 Bionic with the exact staged
      bootstrap and a signed non-main repository package.
- [ ] For the runtime backend, label whether evidence is Termux Runtime PRoot,
      fast namespace, enforcing MicroVM, or physical Android. Never use one
      label as evidence for another.
- [ ] Verify exact package query/install, executable output, DNF history,
      tamper rejection, undo, and restored sorted NEVRA inventory.
- [ ] Use an enforcing Android MicroVM at an integration/release milestone for
      SELinux or kernel-sensitive behavior. A PRoot result does not qualify
      kernel-enforced SELinux.
- [ ] Upload secret-free logs, runtime identity, hashes, and transaction
      evidence. Confirm disposable runner state is removed.

## Source coverage and integration

- [ ] Reconcile the signed source inventory with the planned catalog and its
      exact current counts.
- [ ] Resolve or explicitly disposition deferred packages and blocked
      providers, version conflicts, collisions, and architecture gaps.
- [ ] Run the normal project-stack and weekly bootstrap workflows against the
      same pinned dependency ABI; verify that stale DNF packages cannot be
      paired with a changed fmt/runtime stack.
- [ ] Review package ownership and dependency closure for shared bootstrap
      files, packages with install scripts, and packages that require root or
      Android framework services.
- [ ] Obtain release review for the final candidate, key custody, source
      policy, publication target, and rollback plan before any production
      release.

## Current evidence and open gates

- The revision-2 DNF runtime has passed an enforcing ARM64 Bionic MicroVM
  hello-tur install, execution, tamper rejection, and DNF history undo.
- The shared-directory ownership repair has passed host RPM transaction checks
  and the same focused runtime canary on its dedicated qualification branch.
- Full catalog conversion, all-source transactions, production signing,
  release publication, and physical-device behavior remain unqualified.
- The repomd cold-key retry gate passed on native ARM64 Bionic through
  Termux Runtime PRoot: cold import/retry and warm cache-only exact-NEVRA
  queries succeeded; tampered metadata and an unrelated signer were rejected.
  This qualifies the fixture workflow, not production key custody or release.
