# x86 coinstall directory metadata qualification

The previous signed x86 tranche had four shared directory paths with different
directory modes in its RPM headers. Exact source DEBs were downloaded by their
current signed Termux APT indexes and checked against the 108-package signed
manifest hashes. `dpkg-deb --contents` showed the same differing modes in the
source `data.tar` entries, so this discrepancy is in source package payloads,
not introduced by extraction or RPM staging.

| Directory | Source DEB claims |
| --- | --- |
| `/data/data/com.termux/files/usr/glibc` | seven glibc packages `0700`; `libx11-glibc-static` `0755` |
| `/data/data/com.termux/files/usr/glibc/lib` | five glibc packages `0700`; `libx11-glibc-static` `0755` |
| `/data/data/com.termux/files/usr/include/elfutils` | `libelf` `0700`; `libdw` `0755` |
| `/data/data/com.termux/files/usr/var/run` | `dbus` `0700`; `libunbound` `0755` |

The converter accepts an active, content-hashed coinstall policy only for the
exact selected x86 lane. The policy omits these four conflicting directory
ownership entries from the affected RPM file lists; it leaves the source DEB
payload bytes and all other package-specific directory entries alone. An
isolated package conversion without the active policy retains its source
directory entry. The policy content participates in the converter/cache
identity.

The RPM file preflight now rejects any shared directory claim whose mode,
owner, or group differs. A shared directory with identical metadata remains
allowed. This qualification is intended to check both `libx11-glibc` then
`libx11-glibc-static` and the reverse install order in the pinned x86 Bionic
PRoot, with the four exact paths seeded to `0755` as an explicitly labeled
fixture and checked before, after each install, and after history undo.

The first CI run converted and header-checked all 108 historical identities,
then reached the reverse-order runtime case. DNF installed
`libx11-glibc-static` together with its `libx11-glibc` dependency; a following
request for the already-installed dependency correctly produced no history
transaction. The initial harness incorrectly expected a second transaction
ID. The check now records that no-op and undoes the single dependency-closed
transaction. This is a harness correction, not a package conversion failure.
