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

The corrected Wakatime lane completed in CI run `52468272341`: the exact historical signed package was rejected by the baseline header gate; all 11 packages in the selected Wakatime lane passed the new gate with zero baseline directory claims; the rebuilt Wakatime package installed, executed, and was removed by DNF history undo in native x86_64 Bionic PRoot. The runtime snapshots matched before/install/undo. Signed artifact `18122741478` has digest `sha256:25dbb14d99cf1dc6a8e47b9856fe270eab5fb972f28a9b9f4554dfbe1a521208`.

The Termux Runtime PRoot setup creates the four sampled paths as `0700 10001:10001` before the bootstrap ZIP is overlaid. The ZIP has no PREFIX root entry, and overlay extraction does not rewrite these pre-existing runtime directories. The final old-package runtime gate passed in CI run `52470097811`: the immutable signed Wakatime RPM installed and executed (`2.28.5`), DNF history undo removed it, and the normalized RPM inventory returned to its original state. The four shared-directory mode/owner snapshots were unchanged at `0700 10001:10001` before install, after install, and after undo. This PRoot backend did not expose the archive-header mismatch as a runtime permission change. It is distinct from the exact ZIP mode policy and does not establish behavior on physical Android.

The runtime-only evidence artifact is `18124130073`, digest `sha256:0e8d35588310e40eb845867d826301e2b2e74bb138aa641806bf8a7d81139f2e`. The corrected Wakatime transaction in run `52468272341` recorded the same PRoot snapshot values before/install/undo while passing the normalized RPM inventory restoration. Therefore the package-side correction removed the bad shared-directory RPM header claims, but the current PRoot environment masks their runtime effect. The physical-device behavior remains unverified.

The new conversion run rebuilt the selected Wakatime dependency lane (11 RPMs) and checked every RPM in that lane. It did not regenerate the full historical 108-RPM x86 catalog tranche. The other old signed RPMs remain unqualified against this new shared-directory baseline and must not be promoted or assumed fixed by the 11-package lane result.
