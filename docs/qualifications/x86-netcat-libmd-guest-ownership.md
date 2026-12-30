# x86 netcat provider: guest-side `libmd` ownership result

Date: 2026-12-30

## Scope and result

This is a nonpublishing qualification on branch
`qualify/x86-coinstall-persist-2026-12-29`, code head
`fc418596f837277d20f6b82bb752c57b84d56b4e`. It uses the previously qualified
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

- CI run `52709394523`, job `163127611659`, failed at the post-undo `libmd`
  guest-path comparison.
- Commit: `fc418596f837277d20f6b82bb752c57b84d56b4e`.
- Signed candidate artifact `18223386559`, ZIP digest
  `sha256:c7b76f2beb2e0848b90aad8f362aef30e289f741a894903571eebf61ec6a9625`.
- Runtime evidence artifact `18223891553`, ZIP digest
  `sha256:4b59c01603941c688d7320064cb8d7e9df8dbb736aa03b46394f55cca50c8496`.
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

Failed:

1. The guest `libmd` RPM-owned file list had 132 paths. Every path was present
   before install; the pre-install and installed guest snapshots were byte-for-
   byte identical (snapshot SHA-256 `251bb29cb7cb123ac6243f71d7041f1a3f8c9d80a1d7bad2e7c6b1b1a5c2de32`).
2. After undo, the snapshot differed (SHA-256
   `6824ce509af94fb82bfa20e0da078d3332e89370162f15a80d750a59ad966af0`): the
   `libmd` paths that had existed in the base prefix were absent.
3. Because the filesystem comparison failed, the final normalized NEVRA
   before/after-undo comparison was not reached. No full rollback claim is
   made.

The separate base helper/alternatives path snapshots were identical before
and after undo. This run does not establish which RPM, if any, owned the
pre-existing `libmd` paths: the DNF solve selected the signed `libmd` RPM for
installation, but it did not capture a pre-install `rpm -qf` result. A
follow-up owner query should capture `rpm -qf` for each exact path before and
after install if the package/ownership model is changed.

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

## Next checkpoint

Do not call this provider lane release-ready. Before changing the package
contract, run a focused guest `rpm -qf` ownership inventory for the exact
`libmd` RPM file list, compare the pre-existing bootstrap bytes against the
source-bound RPM payload, and decide whether the bootstrap should expose a
source-verified capability marker instead of installing an RPM that owns
already-present unregistered files. Any marker must be backed by a fail-closed
runtime hash/identity check; do not suppress dependencies or relax signature
verification. Then repeat the same signed transaction with full path and
NEVRA snapshots. The D-Bus AF_UNIX IPC issue remains outside this run and is
still unqualified.
