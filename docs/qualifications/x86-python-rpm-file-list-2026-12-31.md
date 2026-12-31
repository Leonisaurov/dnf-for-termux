# x86 Python package file lookup qualification

This is a focused qualification of Termux `debpython.files.from_package()` when a DNF bootstrap contains RPM-owned packages beside dpkg. It is not a release qualification.

## Change and source binding

- Branch: `qualify/x86-supertux-parent-policy-2026-12-31`
- Final recorded head: `8b3799836e1a9c1dd9014808e9ae80d1f77f55a2`
- Pinned unpatched helper SHA-256: `5221d5ab1fa1b3657ae0881a9818e0e0eea6dd20c44fbb460fa8a2e2a6728d0c`
- Patched helper SHA-256: `c9d7ec79d671bb177f9f5858ec0db16e625dc9adddc23e5e567e22d0fca03efb`
- Patch: `compat/termux-python/0001-debpython-rpm-file-list.patch`

The patch keeps dpkg and pacman inventory lookup when the selected manager has a complete installed record. For DNF/RPM packages it verifies RPM package presence and obtains files with `rpm -ql`. A package missing from both databases raises; partial dpkg state and unexpected database errors do not fall through to RPM.

## Focused fixture result

Eight local unit tests passed. CI run `53040942830`, job `164239952213`, completed successfully on commit `73ff274b665c730db9f0512e4f6ac75cd259d135`. It built a local dpkg fixture and a locally signed RPM fixture, verified the RPM signature in the Bionic guest, then ran the actual Termux `py3compile` and `py3clean` commands in pinned native x86_64 Bionic PRoot.

Observed output included:

```text
DPKG_FILES ['/data/data/com.termux/files/usr/lib/python3.14/site-packages/dnf_dpkg_file_list_fixture.py']
RPM_FILES ['/data/data/com.termux/files/usr/lib/python3.14/site-packages/dnf_rpm_file_list_fixture.py']
I: py3clean:144: removed files: 1
I: py3clean:144: removed files: 1
PASS: source modules and unrelated file preserved; both fixture bytecode files removed.
Exception: cannot get content of dnf-package-not-installed-fixture from RPM:
missing-package py3compile exit=0
PASS: missing package raises the expected RPM inventory error
PASS: real py3compile/py3clean used dpkg for a dpkg package and RPM for a signed RPM package; missing and unrelated files behaved as expected.
```

The runtime launcher reported exit 0 for the `py3compile` child even though the traceback showed the expected exception. The workflow therefore asserts the emitted exception and separately asserts that a direct call to `from_package()` raises the expected error; it does not treat launcher status alone as proof. Fixture artifact `18361395770` has ZIP digest `sha256:8d891ac98e3cf38d9c2c6bc688957612334ab600973a695ac1caf03304425d5b`.

## SuperTux integration result

The existing isolated SuperTux workflow now verifies the helper’s pinned base hash, applies the same patch, and checks the resulting patched hash before DNF operations.

On run `53041142441` (commit `34f702aebd31898e82811eafb71a42239c3bc1ff`), the x86_64 Bionic PRoot transaction no longer logged the prior `at-spi2-core` `%post` / `%preun` exceptions. SuperTux reported `supertux2 v0.7.0.1`; `rpm -V` checked 5,450 payload entries and accepted only the expected PRoot rootless UID/GID projection (`root:root` RPM headers represented as `10001:10001`). This run was red later in the separate first-order rollback assertion. Artifact `18361846299`, ZIP digest `sha256:6821fa5a7c0a09b1812f70b07d7af6afc9823b859aceac850a6e243b9e1cd59f`.

The diagnostic retry `53042416639` (head `8b3799836e1a9c1dd9014808e9ae80d1f77f55a2`) made the remaining failure explicit after undoing an install where `share/games` was absent beforehand:

```text
TRACE: supertux-first directory state after undo:
755 10001:10001 /data/data/com.termux/files/usr/share/games
FAIL: supertux-first left share/games behind after undo of an initially absent path.
```

The RPM transaction completed and the Python exceptions were absent. The remaining red gate is this directory residue: `/data/data/com.termux/files/usr/share/games` remains after undo. It is separate from the Python helper change and has not been repaired or waived here. Artifact `18361943814`, ZIP digest `sha256:b7b61af93aebc0480bf207a6c72975215438beb55f3c4310752718654a2bd5dd`.

An earlier unpatched run `53030892117` showed the actual helper defect: `at-spi2-core` `%post` and `%preun` printed `Exception: cannot get content of at-spi2-core` despite scriptlet banners saying “Finished”. The RPM erase and DNF transaction completed, then the runtime job exited red. This is why a successful DNF transaction banner alone was not considered sufficient.

## Limits

These are CI PRoot results, not a physical Android device or SELinux-enforcing MicroVM result. The full SuperTux job remains red due to the post-undo directory residue; no release or whole-catalog qualification is claimed.
