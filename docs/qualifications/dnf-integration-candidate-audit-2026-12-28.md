# DNF integration candidate audit

## Branch ancestry

The candidate merges the previously qualified runtime branch
`qualify/dnf-rev2-key-retention` at
`45c363971b232f46684dfe94495f77c49c0c3c56` with the signed source-pipeline
branch `feat/resumable-apt-source-pipeline` at
`2d7e7a114520c3110f78897974d16aff02709044`. The merge base is
`c485888692e29b08681c48f1b340ff61f05d485f`; `git merge-tree` found no
conflicts. The source-pipeline changes do not overlap any paths changed by
the runtime qualification. The candidate merge commit is
`279fd9d40983788758a4f43312581b8a0ae67e72`.

The candidate preserves the exact qualified revision-2 DNF runtime and the
exact source-pipeline commits. It does not delete the runtime qualification
scripts, evidence, or workflows. No main branch, PR, or published repository
was changed.

## Existing source-pipeline CI evidence

The source-branch baseline run `52259881076` completed successfully at the
exact source head. ARM64 consumer job `161610854835` and x86_64 smoke job
`161610854392` both passed. Its ARM64 plan verified ten signed sources and
counted 5,606 records: 3,310 eligible, 2,243 deferred at the hard size cap,
and 53 blocked. These are the baseline run's dated counts, not the newer
merged-candidate inventory below. It exercised global conversion
de-duplication, incremental conversion and resume, split prerequisite
ordering, and tiered cap handling. It signed staged RPMs and repository
metadata, then used DNF for a three-package download-only transaction and
verified downloaded RPM signatures.

The baseline ARM64 and x86_64 artifacts were IDs `18034344955` and
`18036365197`. These are qualification artifacts, not a complete production
catalog conversion.

The merged-candidate run `52393700232` also passed both jobs. Its ARM64
inventory had 5,613 records: 3,310 eligible, 2,248 deferred, and 55 blocked
(29 missing or versioned providers, 12 source/provider collisions, and 14
superseded versions). Of the deferred set, 627 unique packages exceeded the
hard cap. Its x86_64 inventory had 5,594 records: 3,271 eligible, 2,267
deferred, and 56 blocked (30 missing or versioned providers, 12
source/provider collisions, and 14 superseded versions); 650 unique packages
exceeded the hard cap. Merged-candidate artifacts are ARM64
`18090632408` (`d0ae62d0968290f84f2b44d25f43f480fc4b425c6e47e17f9bd1b0f49d46d71b`)
and x86_64 `18092230287`
(`81b42aaebc33b5e443d1ce9ebb5bf8023977f75230d20d862fe2f2ce72619078`).

## Candidate regression results

On the merged tree, the focused suite passed 73 tests:

- resumable source pipeline, source inventory planner, canary closure and
  signature policy, and global schedule tests;
- bootstrap project-stack, pinned signing key, RPM signature/NEVRA, and RPM
  database tests;
- fmt ABI preflight tests confirming fmt 12 rejects fmt 11 imports.

The earlier revision-2 MicroVM evidence remains tied to the exact qualified
runtime commit and is unchanged by this merge. No duplicate kernel or DNF
build was run for this audit.

## Merged-source runtime canary attempt

One bounded runtime attempt was started on the dedicated branch
qualify/dnf-integration-runtime-canary-2026-12-28. CI run
52395299820, job 162069862764, pinned the prior revision-2 bootstrap
artifact wrapper digest
52b6abdcd2977a14827817d4bbb7bf76ba137b725a3a8beded294ea416d1a5cf and
inner bootstrap SHA-256
7de029de6f9164725fcf07dcf98f651e9ef584f0753e9053d103e29da059b8ab. It
also pinned source artifact 18090632408, wrapper digest
d0ae62d0968290f84f2b44d25f43f480fc4b425c6e47e17f9bd1b0f49d46d71b, and
inner archive SHA-256
96329683e714893e809426809577f9b49aca2cb29b68a9394b2eaaa085e8a6a5.
Both wrappers and inner payloads matched. GPG verified the source manifest
and signed repository metadata; host RPM verification reported the selected
figlet-2.2.5-3.aarch64 RPM digests and signatures OK.

The attempt then failed in runtime provisioning, before a kernel/rootfs
MicroVM build. At 2026-12-28 22:22:02 UTC, the pinned
proot/scripts/build-native.sh --skip-package command stopped with:

```text
ERROR: libtalloc headers/library are missing; install libtalloc-dev (Linux) or libtalloc (Termux).
```

The workflow did not execute the figlet transaction, command, tamper check,
or history undo. No runtime evidence artifact was produced. The first
reproducible fix is to install the same pinned runtime build prerequisites
used by the previously successful revision-2 MicroVM job, including
libtalloc-dev, and verify pkg-config can locate talloc before invoking
build-native.sh.

The parent then authorized one bounded retry on this same isolated branch.
That retry selects the signed non-main package hello-tur-0.3-0.aarch64 from
termux-tur, rather than the termux-main figlet package. Its preflight binds
the RPM to the signed source manifest, checks the signed repository metadata
and RPM signature, verifies the executable path from RPM file metadata,
records RPM dependency metadata, and uses DNF download-only against the exact
bootstrap and isolated signed TUR repository before spending time on the
MicroVM build. The retry's intended guest gate installs hello-tur, runs its
executable, rejects a tampered cached RPM, undoes the transaction, and
compares sorted installed NEVRA inventories. At that point the guest gate was still unverified. This qualification is not evidence of physical Android behavior.

The retry run 52399269315, job 162083279446, passed prerequisite checks,
artifact wrapper and inner hashes, GPG manifest/repository verification,
RPM signature verification, executable-path metadata, and binary inspection
showing the expected Hello TUR. string. It stopped before DNF dependency
preflight and before the MicroVM build because the manifest guard matched the
source version string to the RPM version-release string and found no row.
The signed package identity itself was present and verified. The next
qualification change binds the manifest row by its exact RPM filename and
signed RPM SHA-256, while checking the RPM NEVRA separately. No MicroVM was
built by this run.

## Remaining work

The source planner accounts for the full inventory, but it has not converted
all records. The latest merged-candidate plan had 2,248 deferrals and 55
blocked ARM64 records: 29 missing/versioned providers, 12 source/provider
collisions, and 14 superseded versions. The x86_64 plan had 2,267 deferrals
and 56 blocked records (30, 12, and 14 in those same categories). Resolving
those records, staging the complete catalog, and any production repository
publication remain separate work. The candidate does not claim full-catalog
or production readiness.


## Confirmed directory-ownership defect and corrected qualification

The initial run above exposed a real shared-directory ownership mismatch.
Inspection of the exact bootstrap RPM database and the signed TUR source
package showed that the DEB declares shared prefix directories with mode
0700, while the installed bootstrap packages already own those same
directories with their own modes. The converter had emitted these inherited
shared directories as package-owned RPM `%dir` entries, so RPM correctly
rejected the transaction. The source DEB was pinned by its signed repository
metadata and SHA-256
`2bfeed340d78de987cff1d82aa5adccc8d59e4027daf18f29d8012b88a230494`.

The dedicated qualification branch
`qualify/dnf-bootstrap-dir-ownership-2026-12-28` adds a fail-closed policy
for the exact 531 directories owned by the pinned bootstrap RPM database.
Only those directory entries are omitted from converted packages; files,
symlinks, and package-private directories remain owned and checked normally.
The policy is pinned to the bootstrap RPM database provenance and SHA-256.
Converter identity changed, and stale conversion markers are rejected so
previous RPMs cannot be reused under the new policy.

Host transaction qualification run `52405476074` passed. It proved the
original signed RPM fails an RPM transaction test with the recorded shared
directory conflicts, while a separately rebuilt and ephemeral-test-signed
RPM from the exact same source DEB passes the transaction test and installs
against a copy of the exact bootstrap RPM database. It confirmed that
package files and its unique documentation directory remain RPM-owned while
the bootstrap-owned shared directories do not. The original RPM was not
modified or re-signed. Host evidence artifact `18094643993` contains the
transaction evidence; the workflow also checked the exact policy path set
against the bootstrap database.

## Final bounded runtime result

The same workflow's ARM64 guest job passed in run `52405476074`, on branch
head `56add8f3d19470f61d2a01893ee973d0651e2618`. MicroVM evidence artifact
`18095259347` has wrapper SHA-256
`ffa8c320a197f43ed2d2a7a66c04d1406cc1016728144ffdcd32fd16b27eeec1`.
It used the exact bootstrap wrapper SHA-256
`52b6abdcd2977a14827817d4bbb7bf76ba137b725a3a8beded294ea416d1a5cf` and
inner bootstrap SHA-256
`7de029de6f9164725fcf07dcf98f651e9ef584f0753e9053d103e29da059b8ab`.
The pinned Termux Runtime source was
`proot-termux` commit `0317fa618432d7350f2f2d7a4bc941144cde5643`.
The source DEB SHA-256 was
`2bfeed340d78de987cff1d82aa5adccc8d59e4027daf18f29d8012b88a230494`;
the new, distinct test RPM SHA-256 was
`b03cd62875e469ec71a7c1450c7a1287e08f8b6ece373272d74ba08e38923a29`.
The ephemeral qualification public key fingerprint was
`5939A7A4F01558FFCCCEA6F572453968093DC250`; only the public key and
evidence were retained.

In the ARM64 Android/Bionic MicroVM with SELinux enforcing, DNF5 and libdnf5
reported version 5.4.2.1. DNF installed the signed non-main TUR package
`hello-tur-0.3-0.aarch64`; executing the real guest entry point printed
`Hello TUR.`. A cached copy modified by appending a byte was rejected by
RPM signature/digest verification. DNF history recorded the install, and
`dnf5 history undo last` removed the package. Sorted installed NEVRA
inventories before and after undo were byte-for-byte equal
(SHA-256 `0204d0e8b8070d28bed8b7dda35cb9b6444771c36fb0cd71f74feca46ffeef29`).
The workflow result was:
`PASS: fixed signed TUR hello-tur installed and executed; tampered cache
rejected; DNF undo restored sorted NEVRA inventory`.

The guest log also contains a DNF warning,
`repomd.xml GPG signature verification error: Bad GPG signature`, before
DNF imported the fixture public key. The package RPM was accepted and
installed, and the tampered RPM was rejected, but this warning means this
run does not establish successful verification of the repository metadata
signature. That metadata-signature warning remains open for a separate
focused investigation; signature checks were not disabled.

This was a QEMU TCG ARM64 Android/Bionic MicroVM run with SELinux enforcing,
not a physical Android-device test. The guest recorded KVM unavailable, so
there is no performance claim. It qualifies the narrow signed TUR canary and
the shared-directory ownership correction; it does not qualify the full
catalog, all source repositories, or production publication.

## Remaining work

The source planner accounts for the full inventory, but it has not converted
all records. The latest merged-candidate plan had 2,248 deferrals and 55
blocked ARM64 records: 29 missing/versioned providers, 12 source/provider
collisions, and 14 superseded versions. The x86_64 plan had 2,267 deferrals
and 56 blocked records (30, 12, and 14 in those same categories). Resolving
those records, staging the complete catalog, investigating the repository
metadata signature warning, and any production repository publication remain
separate work. This qualification does not claim full-catalog or production
readiness.
