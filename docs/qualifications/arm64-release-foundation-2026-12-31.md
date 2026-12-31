# DNF release foundation, 2026-12-31

## Scope and branch

This qualification is on `qualify/arm64-release-foundation-2026-12-31` at
`121f18fe9a12a911d6f06464f6c71f5cff872828`. It did not change the default
branch, the active catalogue worker branch, or the paused ARM review branch.
No production signing key or publication job was used.

## x86 RPM 4.18.1-5 gate

CI run `52901349122`, job `163776629737`, passed at
`1c17a66c0d70405b443c39384370e0765cc3ba5b` on
`qualify/x86-coinstall-persist-2026-12-29`.

- The architecture-matched Termux package build produced a local qualification
  DEB with SHA-256
  `d1cbd8a2db488ec3ef5444440a86b00c828cfe45ceb89ed904ddc988898abc44`.
- The test-signed RPM SHA-256 is
  `befd8d7e0cede1bc1c9e1c23874ef5202f3206a1d619c0a00c9347b9c614360c`;
  `rpm -K` reported `digests signatures OK`. The ephemeral test-key fingerprint
  is `87A641942BEDE325065B790D005D68D178FE4A2F`.
- The actual x86_64 Bionic PRoot gate used the native DNF entry point. It
  resolved `rpm-4.18.1-5.x86_64`, printed the one-package upgrade/replacement
  plan with no additional operations, installed the package, and loaded the
  packaged scriptlet-path macro. A signed provider/consumer fixture ran `%post`
  and `%triggerin` through the packaged scriptlet path; DNF history undo
  removed both packages and `rpm --verifydb` passed.
- Build artifact `18303569255` wrapper digest:
  `sha256:7dda8d991f54e0e843817b37b4a7cc14970c3cb3a6dd777e2032c196ca887a0a`.
  Guest evidence artifact `18303469869` wrapper digest:
  `sha256:429833e540704c5fe7d4f476477e6908c065e1b51e4c7e8db40b720cddf8c4b5`.

This is a local test-signed qualification build, not a release package signed
with the upstream production signing key.

## ARM64 signed catalog union

CI run `52903042074`, job `163782164922`, passed on this branch at
`9b2d72fa8be76e426865ececb47700a791a5cc6d`. It assembled and verified the
existing 704-record base, then verified the exact 83-record signed tranche
without reconverting it. The new guard requires disjoint identities, exact
`704 + 83 = 787` union membership, and unchanged prior RPM filename, size,
signer, and digest.

- The 83-record tranche is artifact `18126805966`, wrapper digest
  `sha256:bb656d77159d87b9c2e45687179f0323a214604ad32fff7565bb529563b28b4a`.
  Its test RPM signer is `EF92381FFC281B6589C6976B3BB3DD754BDCEFB7`.
- The tranche evidence verified source metadata for seven sources indexing 787
  package rows. The independent 704 + 83 exact-union report is in artifact
  `18304477450`, wrapper digest
  `sha256:846ebfa97b7434063ca47b3942f7137b6cbbb6b41db79ba664ead74fc81ee80a`.
- The exact ARM64 bootstrap is from artifact `18112567673`, wrapper digest
  `sha256:cc4f2731acca00a24630e40e4ee5f0c85da10b0e2c73295c6c65fc56c4ff0eac`;
  inner bootstrap SHA-256
  `48d0b31dc0d37325453c6ca7c76de161c87bbcaffb8d06c9a693d13ba3346388`.

The union run verifies all 787 catalog identities and their signed artifact
provenance; it does not mean all 787 packages have been installed or executed.

## ARM64 Bionic runtime transaction

CI run `52903831531`, job `163784742253`, passed using the pinned
`proot-termux` commit `0317fa618432d7350f2f2d7a4bc941144cde5643` and native ARM64
Termux Runtime PRoot with `--isolated=net`. The bootstrap version was DNF5
`5.4.2.1`. The test used the exact 83 signed RPM bytes, verified their package
signatures, created local test repodata from those bytes, signed that repodata
with a disposable metadata key, and kept both DNF signature checks enabled.

Commands and observed output from the run:

```bash
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --version
dnf5 version 5.4.2.1

$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 \
    --assumeyes --disablerepo='*' --enablerepo="$repo_ids" install htop-3.5.3-0.aarch64
[RPM]: install htop-3.5.3-0.aarch64: success
Complete!

$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- \
    /data/data/com.termux/files/usr/bin/htop --version
htop 3.5.3

$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 \
    --assumeyes --disablerepo='*' --enablerepo="$repo_ids" history undo "$txid"
[RPM]: erase htop-3.5.3-0.aarch64: success
Complete!
```

The gate compared sorted installed NEVRAs before install and after undo; `cmp`
passed. It also verified that the htop executable was absent after undo. This
does not assert that every generated file or directory in a general transaction
is restored byte-for-byte.

Runtime evidence artifact `18305410697` has wrapper digest
`sha256:1d9547b8a256751b880178747a08b1468968080f73dea2251bb59ca6928295bc`.
An earlier attempt, run `52903688599`, stopped before guest setup because the
runner lacked `libtalloc-dev`; the prerequisite was added and the same immutable
inputs passed in run `52903831531`.

## Additional fix and limits

The architecture-independent RPM primary metadata serializer now preserves
parenthesized rich dependencies as complete XML-escaped names, rather than
truncating them at whitespace. Five local tests cover simple EVR dependencies,
architecture-qualified provides, `or`, nested `and`/`if`, and XML escaping.
The exact-union guard also has five focused tests for disjointness, identity
and digest preservation; the incremental planner has nine resume/accounting
regressions. These are focused local checks, separate from the hosted runtime
and artifact-verification runs above.

Still unverified: full x86 or ARM64 catalog install/run coverage; all
dependencies and scriptlets across the 787 ARM64 rows; SELinux-enforcing
MicroVM behavior; a physical Android phone; graphical Termux:X11; and
production signing, Pages publication, or a user-facing release. The runtime
evidence is from a disposable ARM64 PRoot guest, not a phone.
