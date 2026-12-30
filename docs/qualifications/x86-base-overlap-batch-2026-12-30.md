# x86 Termux base overlap batch qualification (2026-12-30)

This is a bounded x86_64 Termux Runtime PRoot qualification. It is not a
catalog-wide conversion or a production release. The candidate source RPMs
were built from the signed APT snapshot recorded in artifact 18230995852;
the later registration job reused that immutable artifact and did not rebuild
or re-sign packages.

## Inputs and identity

- Branch: `qualify/x86-coinstall-persist-2026-12-29`
- Code head for the passing registration job: `9333b782ab999966f43a3405dec7d0f5b3fd4cd4`
- Signed source conversion run: 52725507830, artifact 18230995852,
  wrapper SHA-256 `f0c2e4f63481d504e2beb3886e88fc018483afd77538ca6608c3beab9e2dce2d`.
- Batch test signer: `7D96EAF05577E0A3AB9DA798611A537CC42A2ADF` (ephemeral test
  signer; public key retained, private key was not uploaded).
- Bionic bootstrap artifact: 18108929644, wrapper SHA-256
  `1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`,
  inner ZIP SHA-256
  `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`,
  RPMDB SHA-256
  `5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac`.
- Runtime source: pinned `Leonisaurov/proot-termux`
  `0317fa618432d7350f2f2d7a4bc941144cde5643`; backend was native x86_64
  Bionic Termux Runtime PRoot with `--isolated=net`.

The seven additional current DPKG identities selected from the signed x86
indexes were: `aosp-libs`, `aosp-utils`, `apt`, `dpkg`, `gpgv`,
`termux-keyring`, and `xxhash`. The signed source DEB SHA-256 values for the
two transaction-qualified inputs are:

| Package | Signed source DEB SHA-256 | Signed RPM SHA-256 |
| --- | --- | --- |
| `gpgv` 2.5.25 x86_64 | `dcd06f9d65c1d4a5a750bc5fc44aa08052cd391854d9f31278dbeeb4451257ec` | `e00c7f90130ec8f512973166dbcc45f89c1b96b9efc8e911e30bd0562917ff1f` |
| `xxhash` 0.8.4 x86_64 | `4fed04df9e8e8f38aac8c21afcba2cf1856113a975b580b25cffdf3083f47e65` | `e055af8100463a68073fe138da73d8a628999ff7e0f4a6bd82d4ac1f911398ad` |

## Results

The batch planner matched each candidate's package, version, architecture,
source, exact signed index row, and payload metadata. It did not claim
equivalence based on a package name alone and made no writes. The original
seven-candidate batch correctly stopped before registration when it found a
cross-candidate `/data/data/com.termux/files/usr/etc/apt` path conflict
between `apt` and `termux-keyring`.

The runtime-only gate revalidated the exact retained stage checksums and
signatures, provisioned the pinned x86 Bionic base, then used only `gpgv` and
`xxhash`, the two nonconflicting candidates whose planner reports were
eligible. It tested and performed RPMDB-only registration with scriptlets
disabled; no candidate payload was installed or executed. It erased both
records, checked that non-RPMDB prefix path/type/mode/owner/size/link snapshots
matched before registration and after erase, checked SQLite integrity, and
compared the normalized installed NEVRA inventory.

Passing run: **52727019646**, job **163186756914**, head above. Observed output:

```text
/home/runner/work/_temp/base-overlap-runtime/rootfs/data/data/com.termux/files/usr/var/lib/rpm/rpmdb.sqlite: OK
ok
[RPM]: install xxhash-0.8.4-0.x86_64: success
[RPM]: install gpgv-2.5.25-0.x86_64: success
[RPM]: Transaction ID 6b34d746 finished: 0
[RPM]: erase xxhash-0.8.4-0.x86_64: success
[RPM]: erase gpgv-2.5.25-0.x86_64: success
[RPM]: Transaction ID 6b34d749 finished: 0
register/erase verified; normalized NEVRA hash before=db3da24ae44fd64eeb5c9021a3dff648c5f8874c8dc9df031334ade32416420f
candidate paths unchanged before/register/erase; rpmdb integrity=ok
```

The shell commands in the workflow include:

```bash
$ "${runtime_cmd[@]}" rpm -ivh --test --justdb --noscripts "${guest_rpms[@]}"
$ "${runtime_cmd[@]}" rpm -ivh --justdb --noscripts "${guest_rpms[@]}"
$ "${runtime_cmd[@]}" rpm -e --justdb --noscripts gpgv xxhash
$ sqlite3 "$prefix/var/lib/rpm/rpmdb.sqlite" 'PRAGMA integrity_check;'
```

The job artifact is **18229704099**, 32,064,635 bytes, digest
`sha256:238b632221a788b869f85ec17427c95be60c36073ed91621446a7c158434dc36`.
It contains the exact staged inputs, signature checks, transaction logs,
before/register/erase payload snapshots, and RPMDB integrity outputs.

## Held candidates and limits

- `aosp-libs`: rejected for existing RPM ownership at the AOSP linker and
  other payload paths, file/directory mode mismatches against the actual
  Bionic base, and missing build-id records. No registration attempted.
- `aosp-utils`: rejected for existing RPM-owned AOSP paths, mode mismatches,
  and missing build-id records. No registration attempted.
- `dpkg`: rejected because its source package directory metadata for mutable
  `/var/lib/dpkg` state differs from the guest. No registration attempted.
- `apt` and `termux-keyring`: each planner result was individually eligible,
  but their candidate RPM headers both claim `/etc/apt`. The batch gate held
  both because this run did not establish a safe shared-directory ownership
  contract. No registration attempted for either.

The earlier inventory/cold-trust qualification remains separate: ten signed
source indexes verified; nine exact current base-overlap identities were
identified, with `libmd` and `termux-licenses` previously validated and
`libbsd` correctly classified as absent. The cold-trust test verified signed
metadata after importing the configured pinned qualification key; it emitted
a bad-signature warning before that configured key import. Tampered metadata
and an unrelated signing key were rejected. A warning-free first-contact
trust path is not established here.

This run does not prove full file installation, package execution, DNF
dependency resolution for these two base records, D-Bus IPC, SELinux
enforcement, or behavior on a physical Android device. Earlier actual DNF
install/execute/undo canaries remain separate evidence. Production signing,
publication, and merging to the default branch were not performed.
