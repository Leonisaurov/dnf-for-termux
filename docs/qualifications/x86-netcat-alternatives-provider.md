# x86 `netcat-openbsd` alternatives provider

## Source evidence

The official Termux `termux-main` x86_64 index was fetched from its configured
HTTPS source and verified with the configured pinned InRelease key
`CC72CF8BA7DBFA0182877D045A897D96E57CF20C`. The captured authenticated inputs
are:

| Input | Identity | SHA-256 |
| --- | --- | --- |
| `InRelease` | signed index | `acdc0b3ba5c7f84f7c6bdab4db35c6bfeb1c5545c819a0f102a3900a61398e7f` |
| `Packages` | x86_64 index | `9dc0e61437d65135cce9f0931e1b1b9c6ae010ba69e7a53531b2592dd6f60534` |
| `netcat-openbsd` DEB | `1.239-1-0`, x86_64 | `f2ac677be5721030b2f4538e551dfb41d875943f948a481a0db1e4f45aa461ca` |
| `dpkg` DEB | `1.22.6-5`, x86_64 | `6a1476e19b6a76f9d093c34ef53d528948a867cbf919dbedf233d7eeb360fea9` |
| `termux-licenses` DEB | `2.2`, all | `a3265cd1cf7d04754f2fb683eaf5b21918263792fd714457127900c1d6d9bcd9` |

`netcat-openbsd` declares only `libbsd` in its APT `Depends`. Its generated
`postinst` and `prerm` check for
`$PREFIX/bin/update-alternatives`, then invoke `update-alternatives` by its
bare command name. RPM scriptlets run with a system PATH, which explains the
observed `update-alternatives: not found` messages despite the absolute-path
guard. The scripts register and remove `nc`, `ncat`, and `netcat` alternatives,
including three manpage slave links.

The signed `termux-tools` DEB does not contain `update-alternatives`. The signed
`dpkg` DEB does: its `bin/update-alternatives` is an Android x86_64 ELF using
`/system/bin/linker64`, with `libmd.so` and `libc.so` as its dynamic imports.
That is a real provider; adding the entire `dpkg` package would also add the
dpkg executable and is unnecessary for the alternatives transaction.

## Candidate code in this branch

The converter now rewrites the two known `netcat-openbsd` scriptlet calls to
the exact absolute provider path already checked by the upstream script. It
adds a hard RPM requirement on `termux-update-alternatives`. The helper RPM
builder extracts only the real alternatives binary, its alternatives README,
manpage, and copyright symlink from the exact signed `dpkg` DEB. It requires
`libmd` and the separate `termux-licenses` RPM; that package owns the symlink's
GPL text target. The targeted workflow converts `termux-licenses` from its
separately pinned official DEB. It does not package the dpkg executable or
replace alternatives behavior with a stub.

Focused scriptlet regression tests pass (`python3 -m unittest
tests.test_netcat_alternatives_translation -v`, 3/3). The converter was also
run against the exact downloaded `netcat-openbsd` DEB control scripts; both
converted scriptlets contain the absolute provider invocation and retain the
`/system/bin/sh` interpreter.

## Qualification boundary

The helper RPM build was not completed in the local workspace because
`rpmbuild` is not installed (`FileNotFoundError: rpmbuild`). A scoped hosted
workflow at `.github/workflows/dnf-x86-netcat-alternatives-qualification.yml`
now pins the three signed DEBs, builds only the license, helper, and corrected
netcat RPMs, retains signed candidates before runtime, and checks native PRoot
install, alternatives links/state, executable help, undo, and normalized RPM
inventory. It does not publish or use production signing keys. The workflow has
not yet run, so no corrected signed RPM or runtime transaction is claimed. The
earlier stage and socket diagnostic artifacts remain immutable and do not
contain this converter fix. The separate D-Bus AF_UNIX `listen()` EACCES result
remains unresolved; this provider change does not alter or qualify that gate.
