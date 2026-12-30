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
| `libbsd` DEB | `0.12.2`, x86_64 | `192eca142a9e91240c160cd855bf6ec7812ebcd2fbd45dd37f5d6dede2b8e48d` |
| `libmd` DEB | `1.3.0`, x86_64 | `09ed2ea7bd9f27e685027165247f23477699edcafb708e685609132fa618c10d` |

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

Hosted CI `52671412488`, job `163003379689`, ran commit
`fb56d5b753b3ccb655636bc8f11c2c1679e7507a` and passed end to end. It authenticated
the exact five DEBs above against the signed current x86_64 Packages index,
built and signed five RPMs with an ephemeral key, verified all signatures, and
byte-compared the helper executable to the original signed `dpkg` DEB. The
candidate artifact is `18206599917`, SHA-256
`5f92976bcfc59b9b7fdf718628cf24bc7354be0621ea7f3a1d1ad7d0e8ca7766`; runtime
evidence artifact `18207574276`, SHA-256
`c83dc0c146f2b0572875d80f7edd7cb98458fd8288347d3801cde0f3c53a8dbf`.

On the pinned native x86_64 Termux Runtime PRoot backend, the actual DNF entry
point reported `dnf5 version 5.4.2.1`. The local signed transaction installed
`netcat-openbsd-1.239^1-0.x86_64`,
`termux-update-alternatives-1.22.6-5.1.x86_64`, `libbsd-0.12.2-0.x86_64`,
`libmd-1.3.0-0.x86_64`, and `termux-licenses-2.2-0.noarch`. The real `%post`
reported `update-alternatives: using .../bin/netcat-openbsd to provide .../bin/nc`
in auto mode. The `nc`, `ncat`, `netcat`, and all three manpage slave links were
checked; `update-alternatives --query nc` listed the provider; and the actual
Bionic binary printed `usage: nc [-46CDdFhklNnrStUuvZz] ...` for `-h`. `dnf5
history undo 1` completed, the generated links and alternatives state file were
absent afterward, and the before/after normalized RPM inventory `diff` passed.
The warning that `makewhatis` is not installed affects only manpage database
refresh, not alternatives registration or package rollback. On first metadata
load DNF requested trust for the configured temporary key, imported it, then
loaded the signed repo and transaction; `gpgcheck=1` and `repo_gpgcheck=1`
remained enabled throughout.

No production key or repository was used. The earlier 319-package stage and
socket artifacts remain immutable and do not contain this converter fix. The
separate D-Bus AF_UNIX `listen()` EACCES result remains unresolved; this
provider transaction does not qualify D-Bus session IPC.

## Signed companion-provider rehearsal

The dedicated hosted workflow now emits a signed companion manifest alongside
the five-RPM local repo. The manifest labels the alternatives RPM as
`synthetic-source-derived`, records its builder and converter digests, the
source repository/key and signed InRelease/Packages hashes, each exact source
DEB filename/version/architecture/SHA-256, the provider NEVRA/RPM hash and
requirements, the triggering netcat NEVRA, and its runtime closure. The helper
contains only the real `update-alternatives` binary and reviewed support files;
it does not ship the `dpkg` executable.

CI run `52674359992`, job `163012969678`, passed at branch head
`682c3ed69698722ab96e474fadf2dc96d3b74fc7`. Its signed candidate artifact is
`18208478101`, SHA-256
`275d43126967935770502788e72208486386311a522d9ade5b9f174f9b8f96bd`; the
runtime evidence artifact is `18209970414`, SHA-256
`daa9180fd321d28a9d7bd38f631cf2bb054e6adcff3c9175ebf72018166b612d`. The
candidate manifest signature verified locally; all five listed RPM payload
hashes matched. The ephemeral RPM signer fingerprint is
`3235F1520EA5FF3E71B584162207AF159CB44ECF`; the Termux source key fingerprint
is `CC72CF8BA7DBFA0182877D045A897D96E57CF20C`. The manifest SHA-256 is
`fd11fc47aee7ac03045beef107132435906836989ab450b3931d84ae3f1025b4`; its
signed source metadata hashes are InRelease
`696ddbde0f6b4df13061ff974fa08205dfde89a63afb94788ad0df808b587fda` and
Packages index
`dfa3c6b63b3caf2257f50d751657999253c52c681991ae815afc5899e693ea0d`.

The exact source rows retained in that manifest are:

| Source package | Version | Architecture | DEB SHA-256 |
| --- | --- | --- | --- |
| `dpkg` | `1.22.6-5` | `x86_64` | `6a1476e19b6a76f9d093c34ef53d528948a867cbf919dbedf233d7eeb360fea9` |
| `libbsd` | `0.12.2` | `x86_64` | `192eca142a9e91240c160cd855bf6ec7812ebcd2fbd45dd37f5d6dede2b8e48d` |
| `libmd` | `1.3.0` | `x86_64` | `09ed2ea7bd9f27e685027165247f23477699edcafb708e685609132fa618c10d` |
| `netcat-openbsd` | `1.239-1-0` | `x86_64` | `f2ac677be5721030b2f4538e551dfb41d875943f948a481a0db1e4f45aa461ca` |
| `termux-licenses` | `2.2` | `all` | `a3265cd1cf7d04754f2fb683eaf5b21918263792fd714457127900c1d6d9bcd9` |

The guest negative case uses the same verified signed repository with
`dnf5 --assumeno --exclude=termux-update-alternatives --disablerepo='*'
--enablerepo=netcat-qualification install netcat-openbsd`. DNF returned
nonzero and reported that `netcat-openbsd` requires the provider, but the
provider RPM “is filtered out by exclude filtering”; no package was installed.
The following positive transaction used the unexcluded repo with
`gpgcheck=1`, `repo_gpgcheck=1`, and `skip_if_unavailable=0`: it installed the
five-package closure, ran the real alternatives `%post`, verified `nc`,
`ncat`, `netcat` plus the manpage slave links and alternatives query, and ran
the Bionic netcat executable (`usage: nc ...`). `dnf5 history undo 1`
successfully erased all five RPMs and restored the normalized NEVRA inventory.
The first metadata access prompted for and imported the ephemeral public key;
DNF then loaded the signed repository. No signature check was disabled.

This is a real signed, nonpublishing Bionic PRoot rehearsal of a coherent local
companion repo, not yet a change to the production catalog planner or
publisher. Release integration still needs a project-owned provider row in
the normal source planning/state path, with the same provenance fields and
the exact changed converter identity. The 319-row older cache remains
incompatible and was not reused or relabeled. No full catalog tranche was
rebuilt. The separate D-Bus local-socket limitation remains unresolved.

## Bounded catalog integration plan

Do not reuse the old 319-row cache identity for the converter change. The
successful candidate is a five-package nonpublishing closure with a signed
provider manifest. The next release candidate should:

1. Carry this companion manifest into the normal planner/state/publisher as a
   project-owned provider row; retain its exact `dpkg` and `termux-licenses`
   source provenance instead of treating it as an ordinary APT conversion.
2. Include `libbsd` and `libmd` only when they are not already present in the
   selected bootstrap/package closure; the runtime gate proved both were
   needed in this pinned bootstrap.
3. Rebuild only the `netcat-openbsd` RPM and provider closure under the changed
   converter identity, then gate all RPM headers, signatures, dependency
   closure, and exact file lists before assembling a candidate repository.
4. Search the selected signed package scripts for other alternatives
   registrations and qualify any discovered packages against the same
   provider. Do not broaden this into a full catalog rebuild until that
   bounded integration is reviewed.

The hosted run above already proves the candidate provider package behavior;
this plan is for wiring it into a releasable signed catalog. No production
publication or default-branch change was made.
