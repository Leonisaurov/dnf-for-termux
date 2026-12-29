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
allowed. The original seeded fixture results below are not evidence of
ordinary first-install behavior. A separate unseeded run used fresh copies of
the exact bootstrap, recorded initial path presence, and exercised both
install orders.

The first CI run converted and header-checked all 108 historical identities,
then reached the reverse-order runtime case. DNF installed
`libx11-glibc-static` together with its `libx11-glibc` dependency; a following
request for the already-installed dependency correctly produced no history
transaction. The initial harness incorrectly expected a second transaction
ID. The check now records that no-op and undoes the single dependency-closed
transaction. This is a harness correction, not a package conversion failure.

## Completed x86 qualification

Run `52480137807`, job `162352385672`, passed on branch head
`7d473aff1f738cf74d46edd9741f83ee086b6984`. The signed-index plan selected
108 historical roots plus 17 exact current-index roots (`hello`, `bc`, `figlet`,
`tree`, `which`, `jq`, `less`, `nano`, `unzip`, `zip`, `dialog`, `ripgrep`,
`fd`, `toilet`, `curl`, `wget`, `procps`). The planner produced 125 schedulable
roots and 149 unique conversion identities (84,999,596 DEB bytes): 149 of 149
batches completed, zero failed batches, zero rejected roots, and zero deferred
conversions. The complete RPM-header conflict gate passed.

The pinned native x86_64 Termux Runtime PRoot ran `dnf5` with network isolation
and explicitly enabled only the signed local `termux-main` and `termux-glibc`
repositories. WakaTime `2.28.5` installed, printed `2.28.5`, and was removed by
`dnf5 history undo`. The new `hello` RPM installed, printed
`hello (GNU Hello) 2.12.3`, and was removed by history undo. Sorted installed
NEVRA lists matched before and after each undo.

For the directory conflict gate, the four exact paths listed above were seeded
to `0755` inside the disposable PRoot fixture. Both
`dnf5 --assumeyes --disablerepo='*' --enablerepo=termux-main,termux-glibc install libx11-glibc`
then `install libx11-glibc-static`, and the reverse request order passed. The
static RPM brings in the dynamic RPM as a dependency, so the reverse request
sequence correctly treated the second dynamic request as already installed
and undid the single dependency-closed transaction. Before/after install and
undo snapshots remained `0755 10001:10001` for all four paths in both orders.
This is a PRoot observation with test-seeded modes; it is not a physical-device
or SELinux-enforcing MicroVM result.

The staged signed RPM artifact is `18126449566`,
`sha256:50f7af6c2ed12590d83b11724cf5e1381280774c0981d2dd01a5eb6552aec347`.
Its ephemeral qualification signer fingerprint is
`E66AB0F6456BF1512A20540D503D0B2F95575F21`. State artifact
`18128415135` has digest
`sha256:bb5dd1a56a90d97434bd53122d1184894c235fffba10b051530435110382530e`;
evidence artifact `18128405131` has digest
`sha256:37428bf24e621d87d26c8abc07b17b69a144dec18a412bd233d01b4a93d4a0c3`.
These are qualification artifacts, not a production release or published
repository update.

## Safe resume across a newer signed index

The current APT signed indexes advanced after the 149-package cache artifact
was produced. The qualification planner now reuses a cached conversion across
that index roll-forward only when the current signed index contains the same
source, package name, version, architecture, and DEB SHA-256, while the
converter identity and cached unsigned RPM digest also match. It writes the
current signed source snapshot ID into the seeded checkpoint row. If the
package digest changes, the old conversion is not reused and the package is
scheduled for conversion.

The regression test
`test_identical_verified_package_cache_survives_unrelated_signed_index_roll_forward`
passes for the identical package bytes and rejects reuse when the DEB SHA-256
changes. The isolated workflow verifies all 149 prior RPM signatures and
cache digests before planning; the first corrected planner pass reported all
149 as reusable. The expanded plan contains 133 exact roots and 166 unique
conversion identities, 17 beyond the immutable prior tranche. The latest
global inventory still reports 59 blocked records and 2,270 hard-cap deferred
records outside those selected roots; those are not counted as completed
catalog coverage.

## Fresh, unseeded Bionic PRoot observations

Run `52483048187`, job `162362163313`, provisioned the pinned native x86_64
Termux Runtime PRoot and overlaid the exact bootstrap, then ran both package
orders with only signed local repositories enabled. Each pair installed,
executed its package payload, and undid the transaction. Normalized RPM NEVRA
sets returned to their pre-transaction values.

Before the first X11 package install, `usr/glibc` and `usr/glibc/lib` were
absent; `usr/include/elfutils` was absent; `usr/var/run` already existed at
`0700 10001:10001`. Installing either X11 order created the two glibc paths
at `0755 10001:10001`; they remained after undo. The elfutils pair, in both
orders, created `usr/include/elfutils` at `0755 10001:10001`; it remained
after undo. The workflow stopped before the dbus/libunbound pair because
`libunbound` was already in the exact bootstrap, a test assumption corrected
in a separate dbus transaction.

Run `52485642182`, job `162370810780`, passed on the exact catalog and
bootstrap artifacts above. The pinned native x86_64 Termux Runtime PRoot ran
`dnf5 version 5.4.2.1`, confirmed `libunbound-1.26.3-1.x86_64` was already
installed and `dbus` was absent, then installed signed
`dbus-1.16.6-0.x86_64` from the local signed repository. The actual
`/data/data/com.termux/files/usr/bin/dbus-daemon --version` printed
`D-Bus Message Bus Daemon 1.16.6`. DNF history undo removed dbus and retained
libunbound; the sorted installed NEVRA inventory matched before and after.
`usr/var/run` remained `0700 10001:10001` before install, after install,
and after undo.

The dbus post-install scriptlet emitted `dbus-uuidgen: not found`, while the
RPM transaction returned success and the daemon executable worked. That
scriptlet command/path remains a package-level follow-up; this run proves the
shared-directory and DNF transaction behavior, not a fully clean dbus
post-install lifecycle.

## Expanded signed x86 tranche and current Bionic transaction gate

Run `52489766930`, job `162384684834`, passed on branch commit
`b062c17cd5c0999c332a09ffbe6f9b741cebeb25`. The planner selected 133 exact
roots (the historical 108 plus 25 named additions) and 166 unique conversion
identities. It reused 149 exact prior conversions after checking the prior
signed manifest, signer fingerprint, every RPM signature, cache digests, and
current signed DEB identities; 17 identities were newly converted. All 17
batches completed, with zero failed batches. The complete 166-RPM header gate
passed against the pinned 659-path x86 filesystem baseline. The earlier run
`52489225609` had already shown why the merged stage is necessary: fresh
conversions completed, but exact verified cache hits had remained outside the
RPM output tree. Commit `b062c17` now stages those exact cache bytes beside the
freshly converted RPMs before the header, signing, and runtime gates.

The live inventory reports 59 blocked records (30 missing/versioned provider,
12 source/provider collision, 17 superseded versions) and 2,270 records
deferred by the hard package-size cap outside the selected roots. Those are
not claimed as converted or runtime-qualified. The qualification signer was
ephemeral, fingerprint `F43C1C057CF855B11DFD752DBFAA84C559372730`.

The signed staged catalog artifact is `18132161397`, digest
`sha256:2c7ace3c05a757237b83735340b44e5c030b1e2bbfdb3275d4b44146088b11d3`.
The evidence artifact is `18131083978`, digest
`sha256:00c38bb1dbe90f43534e581758e813d7e2cbb35d123ade407a5c077ea3bd7801`;
resumable state is `18132051770` (`sha256:dda37722652368597d6ce70732656b7b65df20861860c73518a7b5b7d587673a`)
and the unsigned cache is `18130888401`
(`sha256:949ab454708ef278b2d6578a91efb2b8e0163c12b6ede308cc6b726ddb901ec7`).
All are qualification artifacts; no production key or publication workflow
was used.

In the pinned native x86_64 Termux Runtime PRoot, with network isolation and
only explicitly enabled signed local repositories, the literal command
`dnf5 --version` printed `dnf5 version 5.4.2.1`, `libdnf5 version 5.4.2.1`,
and the plugin API lines. The workflow then ran the equivalent of
`dnf5 --assumeyes --disablerepo='*' --enablerepo=<signed-local-ids> install
wakatime-cli`, confirmed the exact repoquery NEVRA, executed
`wakatime-cli --version` (`2.28.5`), and used `dnf5 history undo <id>`.
Normalized installed NEVRA lists matched before install and after undo.
The actual expanded-root `hello` and `htop` transactions also installed,
executed (`hello (GNU Hello) 2.12.3`, `htop 3.5.3`), and undid successfully.
The X11 static/dynamic pairs were installed in both request orders and
history-undone; the four sampled directory mode/owner snapshots remained
stable across both orders and undo. The libelf/libdw and dbus/libunbound
directory checks also passed in their dedicated runs above. Thus both
WakaTime and htop are real DNF consumers of the freshly staged local catalog,
not just packages selected from metadata.

This is an isolated PRoot qualification, not a physical-device or
SELinux-enforcing MicroVM result. The earlier dbus `dbus-uuidgen: not found`
scriptlet warning remains open; the dbus daemon itself ran, the RPM was
removed by history undo, and the normalized inventory returned to baseline.
The 166-RPM artifact is still not a production release, and the blocked and
size-deferred inventory records remain outside this coverage.

## Expanded tranche follow-up: `which-glibc` and `glibc32`

Run `52492848354`, job `162395078378`, used the current signed x86 indexes and
completed all 327 scheduled conversion batches with zero failures. The
bootstrap-mode gate passed for all 327 RPMs. Signing stopped at the existing
fail-closed shared-directory check:

```
shared directory metadata conflict at /data/data/com.termux/files/usr/glibc/bin:
which-glibc-2.25-0 mode=40700 root:root vs glibc32-2.44-0 mode=40755 root:root
```

This was verified in the official `termux-glibc` signed x86 index, signed by
`CC72CF8BA7DBFA0182877D045A897D96E57CF20C`. Its current `InRelease` SHA-256 is
`807c4079ec83753b5db305e241cc1678823d70b36ac7660a2559a5f2fe8a1d16`; the
`Packages` index SHA-256 is
`08491ab3e124ea6308ab019c7f834da10b74b29784ab0f361d55875f5a7cdf94`.
The exact signed DEBs were fetched and hashed against that index:

| Package | Version | DEB SHA-256 | Depends | Declared conflicts | `/usr/glibc/bin` mode |
| --- | --- | --- | --- | --- | --- |
| `which-glibc` | `2.25` | `4720f36e62a38accc3b6851215d876830f677a26a864f25e55eb4ca67ef9bee8` | `glibc` | none | `0700` |
| `glibc32` | `2.44` | `ee1d1b4e04b90b5443db73fad718205362a9d6a9ce7037421f56b7f18cd4f8d4` | `glibc, glibc (= 2.44)` | none | `0755` |

Their shared non-directory payload paths are absent (zero file/symlink
intersections); the mode disagreement is the `bin` directory entry. Both are
resolved into the expanded source closure. The isolated policy now records
only this exact signed pair and path; the source payload verifier checks the
DEB bytes/modes and a second selected-closure check requires both identities
in the chosen signed plan. Any additional shared file conflict still fails
the RPM preflight. The new policy bytes alter converter identity, so the 327
RPMs from the failed signing run are not outputs for this policy. The bounded
rerun and runtime transaction evidence remain pending.

The next bounded rerun confirmed another source conflict after the `bin` pair
was handled. Run `52494816224`, job `162401740721`, completed all 327 batches
and passed the 327-RPM bootstrap-mode gate, then stopped before signing at:

```
shared directory metadata conflict at /data/data/com.termux/files/usr/glibc/share:
libxshmfence-glibc-1.3.3-0 mode=40700 root:root vs mpg123-glibc-1.33.7-0 mode=40755 root:root
```

The exact `termux-glibc` signed-index DEBs were verified against the same
InRelease and Packages hashes above. `libxshmfence-glibc 1.3.3` has SHA-256
`b8a7d37df61dff6c49cc8ef3fac79b67fc3c95ad9f504385506771e5e2a015c7` and
depends on `glibc`. `mpg123-glibc 1.33.7` has SHA-256
`10505b7834f8da5e585f438cf463b008a50767e2283f2ea44f46fb7c8de6fc88` and
depends on `libmpg123-glibc (= 1.33.7)`. Neither declares Conflicts, Breaks,
or Replaces; their DEBs have no shared non-directory payload paths. The x86
policy now pins this second exact path and pair. As above, the new policy
changes converter identity, so neither failed run's RPM bytes are reused as
outputs. Signing, actual Bionic transaction, and broader tranche coverage
remain pending.

The next policy-qualified rerun found a third conflict. Run
`52496081506`, job `162405990524`, completed the 327 conversions and passed
the baseline header gate, then stopped before signing at:

```
shared directory metadata conflict at /data/data/com.termux/files/usr/glibc/include:
libxshmfence-glibc-1.3.3-0 mode=40700 root:root vs libuuid-glibc-2.42.1-0 mode=40755 root:root
```

Both exact DEBs were verified from the same signed `termux-glibc` index.
`libuuid-glibc 2.42.1` has SHA-256
`4ceefff6f7133681596266bc7db5081d6b6037fbaf163d3c7307048946a306d5`, depends
on `glibc`, and declares no Conflicts, Breaks, or Replaces. The already
verified `libxshmfence-glibc` also depends on `glibc` and declares none. Their
payloads have no shared non-directory paths. The exact source DEB metadata
also shows a second mode disagreement at `/usr/glibc/lib/pkgconfig`; the
policy now records both paths for this exact pair. These policy additions
change converter identity. A fresh conversion/signing/runtime gate is
pending.

Run `52497050443`, job `162409221303`, used the expanded policy through the
`include` and `lib/pkgconfig` paths, then found another exact shared directory
at `/data/data/com.termux/files/usr/glibc/share/man`:
`which-glibc 2.25` (`0700`) versus `libblkid-glibc 2.42.1` (`0755`). Both
signed DEBs have no shared file paths. Their current signed-index DEB hashes
are `4720f36e62a38accc3b6851215d876830f677a26a864f25e55eb4ca67ef9bee8` and
`bdfb7ecee961e49b18d9eca138235335904a8ecc79717861fb5295d1930a95c8`.
`libblkid-glibc` depends on `glibc`; its `Breaks` and `Replaces` metadata name
only old `util-linux-glibc` versions, not `which-glibc`. This exact path/pair
is now in the policy, still subject to selected-closure verification and the
unchanged file collision gate. The 327 batches completed, but signing and
runtime did not run in this attempt.

## Whole-tranche source directory preflight

To stop discovering one source mode conflict per expensive conversion run, I
scanned the exact 327 package identities from the immutable selected-closure
evidence for run `52498281275`. The scanner reverified each exact DEB size and
SHA-256 against its current signed APT index, then read directory modes from
the DEB `data.tar` payloads. It found 24 shared paths with differing source
modes: 11 paths already present in the 659-path bootstrap filesystem
baseline, and 13 non-baseline paths covered by the explicit x86 exclusion
policy. The preflight now runs before conversion and fails if the observed
non-baseline path set differs from that policy.

The new source-backed non-baseline paths are:

| Path | Signed source pair used as the mode-conflict witness |
| --- | --- |
| `/data/data/com.termux/files/usr/glibc/include/GL` | `libglvnd-glibc 1.7.0-1` (`0700`) and `mesa-dev-glibc 24.2.6` (`0755`) |
| `/data/data/com.termux/files/usr/glibc/lib/bellagio` | `libomxil-bellagio-glibc 0.9.3` (`0700`) and `libomxil-bellagio-glibc-static 0.9.3` (`0755`) |
| `/data/data/com.termux/files/usr/glibc/lib/omxloaders` | `libomxil-bellagio-glibc 0.9.3` (`0700`) and `libomxil-bellagio-glibc-static 0.9.3` (`0755`) |
| `/data/data/com.termux/files/usr/glibc/share/man/man3` | `libxinerama-glibc 1.1.5` (`0700`) and `libblkid-glibc 2.42.1` (`0755`) |

For these pairs, signed index metadata resolves them together (including the
static/dynamic dependency pairs), and direct DEB listings showed no shared
non-directory payload paths. The normal all-RPM file collision preflight is
unchanged and still rejects any non-identical file or symlink collision.
Together with the previously listed `bin`, `share`, `include`, `pkgconfig`,
and `man` cases, the selected 327-package scan now has no uncovered
non-baseline directory mode conflict.

Machine-readable scan: [`x86_64-327-source-directory-mode-scan.json`](evidence/x86_64-327-source-directory-mode-scan.json), SHA-256
`f20075753a1791b539e5c715a441eda0d6d28919fa0d53798f4c4fcac06e8a53`. It
records all 327 verified DEB identities, 167,586,548 bytes, signed source
index proofs, and 1,391 exact directory claims across the 24 conflicting
paths. This scan is evidence for the selected source snapshot, not a claim
that future indexes or package tranches have the same conflict set.

## Final 327-package x86 qualification

The final policy-qualified run succeeded: GitHub Actions run `52501476048`
on branch `qualify/x86-coinstall-directory-policy-2026-12-29`, commit
`fea196801c9a69c064dcff13ce8a46046f6d9b4e`. All 327 selected conversions
completed with zero failed batches. The signed catalog artifact is
`18137885500` (GitHub digest
`sha256:64658517cf3a95cca8e86135adc6071feb8eae6ab6356c0666357be1eadcc64c`);
the matching cache, state, and evidence artifacts are `18136941794`,
`18136932795`, and `18136409362`. Their GitHub digests are respectively
`sha256:1b285dea5e6e0c20e1d7f0cff511680ff3a0fd02361a83f1d39ba9de7312b076`,
`sha256:4822081be5e2ffe16d175b255d1dce98f584b9ee8ef2e2b2bac11ef416cc8cc0`,
and `sha256:980777f8ed08d5bdeafd14aa10e251410573c8aa273377da09d8a121762894be`.
The 327-record signed source manifest has SHA-256
`b712dc584b3f4fbb3e08cf08475f32fe4718ee97c4eeff90715a5325c06abb3`.
The ephemeral qualification key fingerprint is
`696B92F000CEAA4897A53050DADDF97CC4C18F0D`; catalog and source-manifest
signatures verified against that retained public key. It is a test key.

Preflight verified 327 exact DEBs from signed APT indexes (167,586,548 bytes),
found 24 shared directory mode conflict paths, classified 11 as existing in
the bootstrap filesystem and 13 under the exact pinned x86 directory policy,
and passed the strict RPM header gate. The general RPM file preflight found
674 shared directories and zero identical shared files. The preflight scan
artifact is `evidence/x86_64-327-source-directory-mode-scan.json` with SHA-256
`f20075753a1791b539e5c715a441eda0d6d28919fa0d53798f4c4fcac06e8a53`.

The actual runtime backend was pinned native x86_64 Termux Runtime PRoot
Bionic, isolated to signed local repositories; it was not a physical Android
device or an SELinux-enforcing MicroVM. The gate ran `dnf5 --version`
(`dnf5 version 5.4.2.1`, `libdnf5 version 5.4.2.1`), installed and ran
WakaTime (`wakatime-cli --version` → `2.28.5`), GNU Hello
(`hello (GNU Hello) 2.12.3`), and D-Bus (`D-Bus Message Bus Daemon 1.16.6`),
then undid each transaction. The D-Bus scriptlet created machine-id without
the prior `dbus-uuidgen: not found` warning. Before/after normalized RPM
inventory hashes matched for the transactions
(`bfee7cb29c13d886ac3ee04756938ee4398d9aed704e3ccb089ee400bbb18948`).
The co-installation and directory snapshot gate also passed; its snapshot
hash was
`4ea38e783f88961b5d9939cc77ef3abbbb5bac5f4db189aeee557f0bb6d8b74f`.

This qualifies the exact selected 327-package tranche and runtime scenarios.
It does not qualify the entire indexed catalog: the run snapshot still had
1,680 deferred records (1,650 individual package size-cap cases and 30
dependency-closure storage-cap cases) and 63 blocked records (30
missing/versioned providers, 12 source/provider collisions, and 21
superseded versions). These need explicit follow-up before a full-catalog
claim or production release.
