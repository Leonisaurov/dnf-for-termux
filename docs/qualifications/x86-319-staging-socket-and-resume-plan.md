# x86 staging and local socket qualification

## Immutable x86 staging input

The dedicated qualification branch is `qualify/x86-coinstall-directory-policy-2026-12-29`.
The signed, non-release staging bundle is artifact `18205487206`, wrapper SHA-256
`f6ca2ed5f1c34d5dca2d4135a008abb40b7cffb2badf84a2384d30a28280eb2e`. It contains
319 signed RPMs, 319 exact unsigned cache RPMs, lane checkpoints, the signed source
manifest, its public key, source snapshots, and policy state. The manifest signer
fingerprint is `A7D91AADCFCDAE25D636B997B05DAAA44F6431AA`. Its internal unsigned
cache SHA256SUMS digest is `b3e6f42b91c631fb32563b37dae62e569b11bae9c1b483be6cc3a713faa5223f`;
the signed output SHA256SUMS digest is
`1f4c1a4992c80671398985770ab2b04968ff794bd7b166b3351454df55e58a22`.

The exact current identity fields independently recorded with the staging evidence are:

- `source_verifier`: `05798d4da2bd73c1c09ded3a5e3048a36889fc8528417c2f0a9f60fd17f280fa`
- `pipeline`: `b2dd199cb9302489ff1a17044049246a7ec2ec3ccc0a4f497cb6139fd57223a1`
- x86 shared-directory policy: `36de4cad15db408b12e9df799190bb4ed008a295db970ceb080ba53b8ee9d12e`

CI `52663792701` verified the signed source identity set and rebuilt the selected
319 current identities with zero conversion failures. Accounting was 325 current
source matches from the 327-row prior state, zero exact old converter-cache reuse,
319 selected identities rebuilt, six current identities not staged, and two stale
identities retained only in the previous immutable artifacts. This is not a 520-row
catalog: the selected 319 count and the source-match count are distinct.

## Runtime socket evidence

All runs below use the pinned `proot-termux` commit
`0317fa618432d7350f2f2d7a4bc941144cde5643` and the unchanged runtime invocation
`termux run --backend proot --isolated=net` with the pinned x86_64 bootstrap.
These are native x86_64 Bionic PRoot results, not a physical device or SELinux
MicroVM result.

- CI `52666045999` validated the exact staged wrapper SHA above, the signed manifest,
  signer fingerprint, and all 319 RPM signatures. `dnf5 --version` returned
  `5.4.2.1`. DNF installed and undid dbus; the normalized package inventory matched
  after undo. The machine-id was absent before install, present after install, and
  unchanged after undo at SHA-256
  `8b42c3f22b38e0e4ba272ad60a34d8275aa4345036242a167986b46a7797d366`. D-Bus daemon
  startup failed at listen for both a pathname address and an abstract address with
  `Permission denied`, before a `ListNames` client call.
  Evidence artifact `18206640080`, SHA-256
  `b0b36d282be89107c2afce4e8861aeea4b44eb64bb940ce265f3c883303bf2f7`.
- CI `52667809959` repeated staged bundle validation and added a standalone
  `netcat-openbsd` AF_UNIX pathname probe. The package-owned binary's listen exited
  1 with `/data/data/com.termux/files/usr/bin/netcat-openbsd: Permission denied`;
  connect was not attempted. D-Bus pathname and abstract listener probes also
  failed with `Permission denied`. The netcat RPM's post-install and pre-uninstall
  scriptlets reported `update-alternatives: not found`; the DNF install completed,
  but history undo could not complete that package's pre-uninstall scriptlet. This
  is a separate package scriptlet/runtime integration issue, not evidence of a
  successful package rollback. Evidence artifact `18206572990`, SHA-256
  `004551382b2b12f12608f99660db6556e2338d8bfc447325e84529e1bbb4ca2f`.

The D-Bus-only install/undo gate from `52666045999` and the independent package
transactions from `52663792701` remain valid. The broader session gate is still
blocked: no successful AF_UNIX listener or `ListNames` call has been observed under
this PRoot isolation. Do not change `--isolated=net` to force a pass.

## Next expansion toward the prior 520 identity target

The next run should import the 319-row staging bundle as an exact resumable checkpoint,
not reuse the old 327-row converter cache or repeat the 319 conversions. Before
planning, check the wrapper digest, root SHA256SUMS, signed manifest signature and
fingerprint, all 319 RPM signatures, checkpoint-to-manifest identity, and the exact
converter and directory-policy identities above. Adapt the staging layout for
`seed-verified-x86-resume.py` by copying `checkpoints/<lane>.json` to
`state/checkpoint-<lane>.json`, and placing the manifest, detached signature, and
public key in the verifier's expected signed root. Keep signed and unsigned RPMs at
their exact lane/source paths. Run the verifier for 319 rows and require every cached
RPM digest and signature to match before seeding any new lane.

Then fetch and authenticate the current signed indexes, reusing the staged source
snapshots where applicable. Compare identities as the full tuple
`source/name/version/architecture/DEB SHA-256`; compare conversion keys separately.
Build a deduplicated union against the previous 520-row manifest. Revalidate each of
its 200 previously net-new rows against the current signed indexes. Rebuild only
current, non-overlapping identities absent from the exact 319 cache; count cache hits,
new source identities, stale rows, and rebuilt bytes separately. The 6 current prior
identities not staged may be candidates for rebuild if selected and still exact;
the 2 stale identities remain historical. Do not infer a 520 total by adding counts
without checking the identity-set overlap.

Keep complete dependency closures, current file and shared-directory policy gates,
source-size caps, signature checks, and failure reporting. Upload signed outputs,
unsigned cache, checkpoints, source manifest, key, and checksum manifests before any
runtime gate. Use a small real DNF transaction for the next new package subset and
preserve the exact results even if the separate socket gate remains blocked. The
`netcat-openbsd` scriptlet problem must be resolved or clearly excluded as a runtime
limitation before treating that package's rollback as qualified.
