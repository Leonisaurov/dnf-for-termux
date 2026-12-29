# x86_64 shared directory mode qualification

Status: isolated qualification work. This branch does not publish to Pages or release a production artifact.

## Exact baseline

The filesystem baseline is the transaction-qualified bootstrap artifact `18108929644` from run `52440727171`. Its wrapper digest is `sha256:1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`; the inner `bootstrap-x86_64.zip` digest is `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`. Its RPM database digest is `5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac` (107 rows, SQLite integrity passed).

`config/termux-bootstrap-shared-directories-x86_64.tsv` records all 658 real directory entries in the exact ZIP and the synthetic Termux PREFIX root created with mode 0755 by the pinned runtime setup. It carries 659 paths, exact modes, and source hashes; its digest is `57e625b26139ce31012e86507b56f0738fedfbdb83eaa6460a0940536a6bdb62`. The older four-path RPM database roster remains a separate input and was not broadened or relabeled. ZIP symlinks and runtime-created cache directories are excluded.

## Observed defect and gates

The immutable x86 catalog artifact `18120763107` (run `52465369672`, SHA-256 `39f5bfc8fa09c7e15f54702c3931c0327fce0952a2766fe1ed0663f6ad231497`) contains 108 signed RPMs. Independent header inspection found 760 directory claims in 93 RPMs set to 0700 where the exact bootstrap has 0755. Wakatime 2.28.5 claims the shared PREFIX, `bin`, `share`, and `share/doc` at 0700. The prior transaction did execute Wakatime and undo it, but did not snapshot directory modes; this is a header defect that requires a runtime comparison before a corrected catalog tranche is qualified.

The x86 converter now excludes directories found in this complete filesystem baseline while retaining package-specific directories. The conversion revision includes converter code, the target manifest, the original RPM-owned roster, and the shared-baseline bytes, so the old cached RPM conversions cannot be reused under the new identity. ARM's roster and policy bytes are unchanged on this branch.

The new header gate checks every converted RPM against baseline mode and `root:root`, before signing. It rejects the exact immutable old Wakatime artifact in CI and permits corrected headers while keeping package-specific directories owned. The Bionic workflow snapshots PREFIX, `bin`, `share`, and `share/doc` before install, after install, and after DNF history undo; it requires those snapshots to match and the normalized RPM inventory to restore exactly.

## Qualification boundary

The exact historical signed tranche remains immutable evidence. A new ephemeral test signer may sign only outputs rebuilt from verified source inputs; its public key and hashes must be retained in the qualification artifact. This work is not a production signature, release, or qualification of all x86 catalog packages. The focused tests cover the old Wakatime header rejection and corrected-header acceptance; CI and native x86_64 Bionic PRoot execution results will be recorded here once this branch has run.
