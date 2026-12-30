# x86 netcat provider: guest-side `libmd` ownership result

Date: 2026-12-30

## Scope and result

This is a nonpublishing qualification on branch
`qualify/x86-coinstall-persist-2026-12-29`, latest code head
`1830e14fc03fbacdd28781214d25c0c5a1cc1fcb`. It uses the previously qualified
x86_64 bootstrap ZIP (artifact `18108929644`, wrapper SHA-256
`1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`, inner
ZIP SHA-256 `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`)
and pinned PRoot Termux Runtime `0317fa618432d7350f2f2d7a4bc941144cde5643`.
This is a native x86_64 Bionic userland under PRoot, not an Android device or
SELinux-enforcing MicroVM.

The run is **failed / not qualified for rollback**. It found that the signed
`libmd` RPM claims files which were already present in the bootstrap prefix.
Guest-side snapshots show the files had the same mode, owner, and SHA-256
before and immediately after installation, then became absent after
`dnf5 history undo`. The package database transaction therefore did not
restore the pre-transaction filesystem even though the base helper/doc/link
snapshot returned to its initial state. No final NEVRA equality check ran
because the guest filesystem assertion correctly stopped the job.

## Run and immutable evidence

- CI run `52709394523`, job `163127611659`, first failed at the post-undo
  `libmd` guest-path comparison.
- Follow-up CI run `52710157138`, job `163130121458`, captured exact guest RPM
  ownership before install, after install, and after undo; it failed at the
  same fail-closed path comparison.
- Latest commit: `1830e14fc03fbacdd28781214d25c0c5a1cc1fcb`.
- Run 1 signed candidate artifact `18223386559`, ZIP digest
  `sha256:c7b76f2beb2e0848b90aad8f362aef30e289f741a894903571eebf61ec6a9625`.
- Follow-up signed candidate artifact `18223504237`, ZIP digest
  `sha256:ba0d9ed3ec82144fc62020b4250670531d1670e65c46f2f46495b8cf79f88c26`;
  ephemeral signer fingerprint
  `53C1D9628734AFF27E36542CC288AB040395B786`.
- Follow-up `libmd-1.3.0-0.x86_64.rpm` SHA-256:
  `7c8271ba9d1a8c57d219831b21f53a8ab108bef281b60153df54ec1aeaed4690`.
- Run 1 runtime evidence artifact `18223891553`, ZIP digest
  `sha256:4b59c01603941c688d7320064cb8d7e9df8dbb736aa03b46394f55cca50c8496`.
- Follow-up runtime evidence artifact `18224376310`, ZIP digest
  `sha256:dc1f80689174ad7e9c4dad91cf4bc7e162e3c1497f5f915867ae2a894d2a0d0d`.
- Runtime fixture signer fingerprint:
  `92AEC1086179BB6CB351C597BDB1A7BBFB8B55D3` (ephemeral test key).
- Exact `libmd-1.3.0-0.x86_64.rpm` SHA-256:
  `95ef96496c992ebb849d7434ec959eb655ad23b09e32ce674ca8d926ae44f100`.
- `libmd-rpm-filelist.txt` SHA-256:
  `457590a166b918b4257c7c1e3eccd7068017d470b53da76591a363cc29712db0` (132
  paths).

## Named scenarios

Passed:

1. DNF5 entrypoint executed in the guest: `dnf5 version 5.4.2.1`.
2. Excluding `termux-update-alternatives` failed the `netcat-openbsd` solve
   with the expected missing-provider error.
3. The signed local repository installed `libmd`,
   `termux-update-alternatives`, and `netcat-openbsd`; the netcat `%post`
   registered `/bin/nc` through Termux `update-alternatives`.
4. The actual guest `/bin/nc -h` command exited 0 and returned usage text.
5. The dangling-symlink fixture was detected by the absence guard.
6. The bootstrap's existing `update-alternatives` helper and dpkg copyright
   path snapshots matched before and after undo.

Trust-path caveat: the first cold DNF `makecache` emitted
`repomd.xml GPG signature verification error: Bad GPG signature` before DNF
imported the ephemeral repository key. After the key-import prompt, DNF said
the key was successfully imported and metadata cache was created; the actual
install proceeded. The workflow also verified the generated detached
signature with GPG on the host. Because the initial DNF warning remains in the
raw log, this run does not claim a clean cold-cache DNF signature gate.

Failed:

1. The guest `libmd` RPM-owned file list had 132 paths. Every path was present
   before install and `rpm -qf` reported all 132 as unowned. After install,
   `rpm -qf` reported all 132 owned by `libmd-0:1.3.0-0.x86_64`. The
   pre-install and installed guest snapshots were byte-for-byte identical
   (snapshot SHA-256
   `251bb29cb7cb123ac6243f71d7041f1a3f8c9d80a1d7bad2e7c6b1b1a5c2de32`).
2. After undo, the snapshot differed (SHA-256
   `6824ce509af94fb82bfa20e0da078d3332e89370162f15a80d750a59ad966af0`): the
   `libmd` paths that had existed in the base prefix were absent.
   `rpm -qf` then reported all 132 unowned because each path was missing.
3. Because the filesystem comparison failed, the final normalized NEVRA
   before/after-undo comparison was not reached. No full rollback claim is
   made.

The separate base helper/alternatives path snapshots were identical before
and after undo. The second run directly established the ownership transition
for every `libmd` path: unowned-but-present before, owned by the new `libmd`
RPM after install, unowned-and-missing after undo.

## Literal guest commands and observed output

The workflow invokes the actual guest runtime as follows (the runtime path is
the pinned PRoot Termux Runtime executable):

```bash
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --version
dnf5 version 5.4.2.1
libdnf5 version 5.4.2.1
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 \
  --assumeyes --disablerepo='*' --enablerepo=netcat-qualification install netcat-openbsd
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- \
  /data/data/com.termux/files/usr/bin/nc -h
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 \
  --assumeyes --disablerepo='*' --enablerepo=netcat-qualification history undo 1
Complete!
```

The install output included:

```text
>>> update-alternatives: using /data/data/com.termux/files/usr/bin/netcat-openbsd to provide /data/data/com.termux/files/usr/bin/nc (nc) in auto mode
```

The failed rollback comparison emitted these exact guest states:

```text
/data/data/com.termux/files/usr/lib/libmd.so file:700:10001:10001:db04082c76e21a3b81cb16b55163e4b3feea2aba3552ea9ef858b10adef1b347
/data/data/com.termux/files/usr/lib/libmd.so absent
```

The immediate pre-install/installed snapshots both had SHA-256
`251bb29cb7cb123ac6243f71d7041f1a3f8c9d80a1d7bad2e7c6b1b1a5c2de32`; the
post-undo snapshot had SHA-256
`6824ce509af94fb82bfa20e0da078d3332e89370162f15a80d750a59ad966af0`.

The guest owner query produced these exact records for a representative path:

```text
/data/data/com.termux/files/usr/lib/libmd.so	unowned	file /data/data/com.termux/files/usr/lib/libmd.so is not owned by any package
/data/data/com.termux/files/usr/lib/libmd.so	owned	libmd-0:1.3.0-0.x86_64
/data/data/com.termux/files/usr/lib/libmd.so	unowned	error: file /data/data/com.termux/files/usr/lib/libmd.so: No such file or directory
```

## Next checkpoint

Do not call this provider lane release-ready. Before changing the package
contract, compare the pre-existing bootstrap bytes against the source-bound
RPM payload and decide whether the bootstrap should expose a source-verified
capability marker instead of installing an RPM that owns already-present
unregistered files. Any marker must be backed by a fail-closed
runtime hash/identity check; do not suppress dependencies or relax signature
verification. Then repeat the same signed transaction with full path and
NEVRA snapshots. The D-Bus AF_UNIX IPC issue remains outside this run and is
still unqualified.

## Exact base ownership registration follow-up

The initial follow-up run `52713505693`, job `163141287587`, stopped at a
comparison-harness error. It compared `rpm -qpl libmd` directly with
`dpkg-query -L libmd`; DPKG included implicit parent directories in addition
to the 132 payload entries. The run preserved its signed candidate as artifact
`18225736135` (`sha256:814fc80d9a12d23f634c4117d4d60d092a5d7fc57393f873d2d3f87754e1a8ca`)
and failure evidence as artifact `18224759429`
(`sha256:280058660759a62de303999056c43697d0d26b400f688777a003e21b52995552`).
The guest had confirmed the base package identity as `libmd 1.3.0 x86_64`,
but the comparison stopped before registration or DNF.

The corrected run `52713781470`, job `163142221778`, at head
`ff578a6dd0352c66a192a570e2935a09e753b36b`, passed. It accepts DPKG's extra
rows only when each is an existing directory ancestor of a payload path; it
still requires all 132 RPM paths to appear in the installed DPKG file list.
Then it compares the signed RPM header with all guest paths by lstat type,
mode, Termux-mapped owner, SHA-256 for regular files, and symlink target.
All paths were unowned by RPM before registration. The workflow verifies the
exact APT-indexed DEB identity (`libmd 1.3.0`, `x86_64`, SHA-256
`09ed2ea7bd9f27e685027165247f23477699edcafb708e685609132fa618c10d`), checks
the test-signed RPM signature, and records only that exact package's RPM
metadata with `rpm -ivh --justdb --noscripts`. It does not install or rewrite
the package payload and does not use `--nodeps`, `--replacefiles`, or a fake
capability. The RPM has no scriptlets. SQLite integrity passed after
registration and again in the generated qualification ZIP.

The immutable run artifacts are:

- Signed package candidate `18223764838`, wrapper SHA-256
  `2ddeb2a980eaf79571daf8b2fccb83f455d073b381884b36dcf77096606af055`.
- Runtime evidence and modified qualification ZIP `18225946402`, wrapper
  SHA-256 `f79bd707145aeab3b2828e21fe220fbda8014dc3a2221536f00842b1a37dfd57`.
  It contains `registered-bootstrap-sha256.txt`, the updated RPMDB,
  before/install/after-undo path snapshots, RPM owner snapshots, complete
  before/after NEVRA inventories, signed repository, and raw command logs.
- The test signer is ephemeral and its public key is retained in both
  artifacts. Detached repository signature verification succeeded. Initial
  DNF trust bootstrap emitted `Bad GPG signature` before DNF imported the
  local test key. After key import, metadata creation succeeded; after
  `clean metadata`, a new metadata fetch succeeded without that error. No
  signature check was disabled. Host `rpm -qp` emitted `NOKEY` during metadata
  reads before the isolated-keyring check; explicit `rpm -K` with the retained
  key and guest `rpm -K` both reported `digests signatures OK`.

Observed command output:

```text
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\t${Status}\n' libmd
libmd	1.3.0	x86_64	install ok installed
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- rpm -K /data/data/com.termux/files/usr/tmp/dnf-netcat-alternatives/libmd-1.3.0-0.x86_64.rpm
/data/data/com.termux/files/usr/tmp/dnf-netcat-alternatives/libmd-1.3.0-0.x86_64.rpm: digests signatures OK
$ RPM_DB_PATH="$RUNNER_TEMP/netcat-sign-db" python3 scripts/verify-rpm-runtime-baseline.py \
    "$RUNNER_TEMP/netcat-artifact/libmd-1.3.0-0.x86_64.rpm" \
    "$RUNNER_TEMP/netcat-artifact/libmd-paths-before-registration.txt" 10001 10001
verified source-bound baseline libmd-0:1.3.0-0.x86_64: 132 paths match type, mode, mapped owner, digest, and symlink target
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --version
dnf5 version 5.4.2.1
libdnf5 version 5.4.2.1
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --assumeyes --disablerepo='*' --enablerepo=netcat-qualification makecache
Metadata cache created.
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --assumeyes --disablerepo='*' --enablerepo=netcat-qualification install netcat-openbsd
>>> update-alternatives: using /data/data/com.termux/files/usr/bin/netcat-openbsd to provide /data/data/com.termux/files/usr/bin/nc (nc) in auto mode
Complete!
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- /data/data/com.termux/files/usr/bin/nc -h
usage: nc [-46CDdFhklNnrStUuvZz] [-I length] [-i interval] [-M ttl]
$ TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- dnf5 --assumeyes --disablerepo='*' --enablerepo=netcat-qualification history undo 1
Complete!
```

The exclusion solve returned the expected missing-provider error and left
`netcat-openbsd` absent. The signed install, actual `nc -h`, alternatives
queries and history undo passed. All 132 libmd paths remained present and
their before/install/after-undo snapshots matched; the normalized RPM NEVRA
inventory before registration/transaction and after undo also matched. The
`nc -h` exit status is retained in the runtime artifact. This proves the
specific libmd base ownership case under native x86_64 Bionic PRoot, not on a
physical Android device or SELinux MicroVM.

The broader read-only overlap audit of all 319 previously staged signed RPMs
was not completed: the authorized GitHub artifact download for prior bundle
`18205487206` returned `Action failed` / `UNKNOWN`, so no 319-RPM payload bytes
were materialized for that scan. No conclusion is made that this is unique to
libmd. The existing source directory-mode scan is not a substitute for a
base-filesystem overlap inventory. The D-Bus socket `ListNames` gate also
remains unqualified under this PRoot backend.
