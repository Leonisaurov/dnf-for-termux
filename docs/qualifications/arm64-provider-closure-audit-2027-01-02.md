# ARM64 provider closure audit (offline checkpoint)

This is an offline audit of the exact 787-row ARM64 manifest retained from the prior signed tranche. It does not replace the later 1,199-row runtime union or assert that a package-name row satisfies an RPM `Provides` relation. DNF's authenticated repository metadata and RPM headers remain authoritative for a usable provider.

## Evidence and scope

Input directory: `/tmp/arm64-704-multijob-check`. The detached manifest was retained from prior verified artifact `18111402263` (producer run `52440924809`, outer digest `sha256:4dd698f6ff3e46e849ee988b622db90a8f6cea6f71eae35fe637d9151890e81f`). In this turn, the manifest file SHA-256 was `d142bb3be7808cc5cda0a529d65e04f7e8b5be679a70c5f7112ad1999ac3e5ed`; its detached signature file SHA-256 was `0b18e5835c4ae13c17ac850fad3b21d1b235db307e596a187bb22b11ef01b75f`. The signature was not re-verified here because `gpgv` is unavailable in this workspace; signature verification is inherited from the recorded prior artifact qualification.

The matching `job-0001-signed` directory contains 83 RPM files. The audit checked exact source/version/architecture manifest dependency edges and SHA-256 for RPM files that were locally present. It found 1,302 dependency edges with zero missing exact providers in the 787-row manifest. Of 787 manifest rows, 83 staged payloads matched their recorded signed RPM SHA-256; 704 historical payloads were absent from this local directory. A bounded read-only RPM header reader parsed `NAME`, `VERSION`, `RELEASE`, `ARCH`, `REQUIRES`, and `PROVIDES` for those 83 exact-byte matches. All 83 header names and architectures matched their manifest rows; the headers contained 328 `Requires` records and 162 `Provides` records in total. The RPM signature was not verified by this parser.

## Provider findings

| Name | Exact row in 787 manifest | Recorded source DEB SHA-256 | Recorded signed RPM SHA-256 | Local RPM bytes |
|---|---|---|---|---|
| `m4` | `1.4.21`, `aarch64`, `termux-main` | `9bf98cb08ed3da84bbf44a484765c57d9264e93a7cc1818edcf620f28c541a96` | `c0c1aeaf0a6f486e425f50b0ef24414edc4b41e12a534bb3f6798219d72a22ab` | absent |
| `quickjs-ng` | `0.19.0`, `aarch64`, `termux-main` | `5d49c30b8c76c04ff0c7a8f3918d326a9d8a5b5c1c5788c319ab892b4c32d2ee` | `839878766adc75f2952a0da7e055dc4d2d2c52d6f8606b5a183e389e2e3a397c` | absent |
| `unixodbc` | `2.3.14-1`, `aarch64`, `termux-main` | `2228e3e16adab17b1215ecb75888a51d807d4008aa788f07b81b0bf33836a6f1` | `414ed4a75d30ba835c9ddf63e273aeb53246d863ebc70fd0fe275a1b5dcf77ee` | absent |

The 787 manifest contains `flex 2.7.27-0.aarch64`, and its exact dependency record points to `termux-main:m4=1.4.21`. It does **not** contain the later runtime candidate `flex 2.7.31-0.aarch64`. `edbrowse` is also absent from this older 787 manifest. Those absences do not establish that the packages are absent from a later signed source index or the 1,199-row union.

The runtime plan log for `edbrowse 3.8.19-1` reports no usable `quickjs-ng` or `unixodbc` provider in the repositories and installed RPMDB enabled for that DNF invocation. The log for `flex 2.7.31` similarly reports no usable `m4` provider. The historical manifest proves exact identities existed in an earlier converted union for the three named provider rows, but it does not prove those RPMs were present in the runtime repositories, that their current RPM headers export compatible `Provides`, or that the later 1,199-row union contains the same source versions. No source-to-RPM mapping defect is proven by these results; no package-specific conversion exception is justified. The manifest `dependencies` field is the selected resolved closure, not the original DEB `Depends`/`Pre-Depends` text. The staged files do not include the source DEBs or raw control stanzas, so comparing every closure row directly to a package RPM `Requires` array would incorrectly treat transitive dependencies as direct requirements. Exact source-constraint-to-header comparison is therefore not available from this evidence.

## Index and payload boundary

The source inventory records the 2026-12-28 signed `termux-main` aarch64 index hash as `a0ca32469f05751bd9606ca0d78c4e70b8990be952850a272227ae198cba96d4`. The locally retained `/tmp/termux-Packages-aarch64.gz` decompresses to `185de225dfc34be35f87c66f6b9f04711b7ef34d829594a348f5a27c192b5c5e`, so it does not match that recorded index hash. The other local file, `/tmp/termux-main-Packages.gz`, decompresses to `eeb3e8488f00e274d6be488e5bc5705fe01b470a4e414a534b8f9fcb4f44c7dc`; the saved 2026-12-30 InRelease binds that hash to `main/binary-x86_64/Packages`, not aarch64. Neither is a usable substitute for the exact current ARM64 signed index.

The larger 1,199-row union and the missing historical provider RPM bytes were not materialized from the timed-out/403 artifacts. No artifact retrieval was retried. A local Termux Runtime probe also found no ready ARM64 guest: `termux doctor --json --arch aarch64` reported `runtime not provisioned`, `PRoot unavailable`, and `QEMU user emulator unavailable`; `termux env list --arch aarch64` returned only its table header. An extracted 209 MiB bootstrap directory exists locally, but it is not a provisioned runtime environment and cannot be executed in this host (no PRoot/QEMU and no native aarch64 Bionic linker). Therefore this checkpoint does not choose or run a new provider closure in Bionic. The next qualification needs the exact currently signed ARM64 source index/union and authenticated RPM bytes for the provider closure, then a ready ARM64 Bionic runtime for DNF plan and install/execute/history-undo. Until then, the `edbrowse`, `flex 2.7.31`, and general provider cases remain unqualified.

## Reproducible checks

```bash
cd /tmp/dnf-arm64-next
python3 -m unittest tests.test_signed_manifest_closure_audit -v
python3 scripts/audit_signed_manifest_closure.py \
  --manifest /tmp/arm64-704-multijob-check/source-manifest-signed.json \
  --payload-root /tmp/arm64-704-multijob-check/job-0001-signed \
  --output /tmp/arm64-provider-closure-audit.json
/workspace/proot-termux/termux-runtime/termux doctor --json --arch aarch64
```

Observed summary:

```text
Ran 9 tests in 0.007s
OK
manifest_records=787 dependency_edges=1302 unresolved_exact_manifest_dependencies=0
payload-sha256-match=83 payload-absent=704 payload-sha256-mismatch=0
parsed RPM headers=83 header identity mismatches=0
requires records=328 provides records=162
```

The checker deliberately reports payload SHA-256 status separately and emits `payload_signatures_verified: false`; it does not confuse a manifest name or digest with a DNF provider or signature check. For example, the hash-matched `htop` header has `Requires: libandroid-support, ncurses, rpmlib(...)` and `Provides: htop, htop(aarch-64)`; `dufs` has `/system/bin/sh` plus `rpmlib(...)` requirements and provides `dufs, dufs(aarch-64)`. Tests cover an exact provider, missing provider, wrong source/version/architecture, duplicate identity, tampered RPM bytes, and valid/truncated synthetic RPM headers.

The runtime capability command returned this relevant output:

```json
{"host_arch":"x86_64","target_arch":"aarch64","userns":0,"proot_namespaces":0,"qemu":0,"qemu_runtime":0,"abi_native":0,"rootfs":0,"native_linker":0,"selected_backend":"none","blockers":["runtime not provisioned: run 'termux setup --arch aarch64'","PRoot unavailable","QEMU user emulator unavailable: install qemu-user or add it to PATH"]}
```
