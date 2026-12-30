# x86 Termux base-package ownership preflight

## Result

The source-aware RPM baseline planner passed in the pinned x86_64 Termux
Runtime PRoot qualification. It distinguishes an exact DPKG-installed package
whose complete payload is already present from a signed package with no base
overlap. Partial payload overlap, source/key/NEVRA mismatch, modified files,
incomplete DPKG file lists, RPM-owned paths, unexpected ancestors, scriptlets,
or an unverified RPM signature fail closed. The planner only writes a JSON
decision; it does not change files or the RPM database.

At commit `a66d99e627ce26e21e05493aac11866ba634ec3b`, CI run `52716885901`,
job `163152660896`, completed successfully on the dedicated
`qualify/x86-coinstall-persist-2026-12-29` branch.

The guest used the previously qualified x86_64 bootstrap wrapper SHA-256
`1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`, inner
ZIP SHA-256
`d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`, and
RPM database SHA-256
`5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac`.
The runtime was the pinned `proot-termux` commit
`0317fa618432d7350f2f2d7a4bc941144cde5643`, backend `proot`, with
`--isolated=net`. This is a Bionic PRoot guest, not a physical Android device
or an SELinux-enforcing MicroVM.

## Exact source and package results

The source manifest was checked against the configured `termux-main` key
fingerprint `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` and signed
InRelease/Packages metadata. The exact DEB digests were:

| Package | Version / arch | Signed DEB SHA-256 | Guest result |
| --- | --- | --- | --- |
| `libmd` | `1.3.0` / `x86_64` | `09ed2ea7bd9f27e685027165247f23477699edcafb708e685609132fa618c10d` | Installed DPKG record exactly matched; 132 RPM paths matched type, mode, mapped owner, file digest or symlink target. Fourteen additional DPKG file-list rows were real directory ancestors. Planner allowed metadata-only registration. |
| `libbsd` | `0.12.2` / `x86_64` | `192eca142a9e91240c160cd855bf6ec7812ebcd2fbd45dd37f5d6dede2b8e48d` | RPM signature verified. Base DPKG record was absent and all 269 candidate RPM paths were absent, so planner returned `no_base_overlap`; no RPM record was added. |

Both RPMs returned `digests signatures OK` after the ephemeral public key was
imported into the guest RPM database. `libmd` had no scriptlets. Its planner
report was `eligible`, registration action was `rpm --justdb --noscripts`, and
`writes_performed` was `false`. The workflow then performed that explicit
metadata-only registration in the disposable guest and verified the same 132
filesystem snapshots before/after plus RPM path ownership and RPM database
integrity. The separate `libbsd` candidate was not registered.

The integration then exercised DNF5 `5.4.2.1`, installed the signed netcat
canary with its alternatives provider, checked `/bin/nc` and slave links,
ran `/bin/nc -h`, and undid the DNF transaction. The sorted RPM inventory
returned to the pre-transaction inventory; `libmd` remained because it had
been registered before the transaction. Shared base paths were compared
before/after the transaction and after undo.

Representative output from the hosted runtime step:

```text
/data/data/com.termux/files/usr/tmp/dnf-netcat-alternatives/libmd-1.3.0-0.x86_64.rpm: digests signatures OK
/data/data/com.termux/files/usr/tmp/dnf-netcat-alternatives/libbsd-0.12.2-0.x86_64.rpm: digests signatures OK
no base overlap for libbsd-0:0.12.2-0.x86_64: DPKG package absent and all 269 candidate paths absent; no registration
eligible exact base registration libmd-0:1.3.0-0.x86_64: 132 paths; 14 implicit directory ancestors; source and RPM signatures verified; writes performed: no
dnf5 version 5.4.2.1
libdnf5 version 5.4.2.1
update-alternatives: using /data/data/com.termux/files/usr/bin/netcat-openbsd to provide /data/data/com.termux/files/usr/bin/nc (nc) in auto mode
```

The literal guest verification command was:

```bash
TERMUX_RUNTIME_STORE="$store" "$runtime" run --backend proot --isolated=net -- rpm -K "$libmd_guest_rpm"
```

The planner invocation is wired into the same workflow with the signed source
manifest, configured source-key fingerprint, package DEB digest, DPKG record
and full file list, lstat/hash snapshot, RPM owner snapshot, installed NEVRA
set, scriptlet report, guest signature result, and ephemeral RPM signer
fingerprint. The planner is tested independently with synthetic fixtures; no
test fixture writes to the package or guest filesystem.

## Artifacts and trust limitation

CI retained two private workflow artifacts, neither containing a private
signing key:

| Artifact | ID | SHA-256 |
| --- | ---: | --- |
| Signed candidate inputs | `18225389051` | `6d259bddf5b9b5e20b4bbe444be72083713a822d37f99d092c4bd0686db96440` |
| Runtime evidence | `18225923553` | `c900262fda8b3d1ea6d1dd71b0c534bf68d3e25df2117c8bb2b3dc67393475c9` |

The candidate signer is ephemeral; the public key and fingerprint are in the
retained artifact. Production keys and publication were not used.

The job did emit `repomd.xml GPG signature verification error: Bad GPG
signature` during the initial DNF repository-key bootstrap request. The
subsequent cold metadata refresh and package transaction passed under
`gpgcheck=1` and `repo_gpgcheck=1`, but this does **not** establish a clean
first-contact DNF trust flow without that initial warning. No signature check
was disabled and no key was accepted outside the configured repository key
path. A clean cold-key interaction remains unqualified.

This stage only compares the two named source packages against the pinned
base. The previously preserved 319-row signed staging/evidence records do not
include RPM payload bytes, so they were not used to assert a full-catalog
installed-file overlap scan. No broad catalog ownership or Android-device
claim follows from this canary.
