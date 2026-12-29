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

The first runtime-only legacy reproduction (`52469085071`) found the Termux Runtime PRoot setup creates the four sampled paths as `0700 10001:10001` before the bootstrap ZIP is overlaid. The ZIP has no PREFIX root entry, and overlay extraction does not rewrite these pre-existing runtime directories. The initial legacy gate expected ZIP-style 0755 at runtime and stopped before package installation. The second run (`52469483416`) installed and executed the old Wakatime package, and its captured mode/owner snapshots remained `0700 10001:10001` after install. The run then failed because its NEVRA baseline was captured after install rather than before it; it was not a DNF or package failure. The PRoot runtime therefore did not expose the archive-header mismatch as a permission change in this environment. A final runtime-only pass is correcting the NEVRA snapshot placement and will preserve the observed PRoot limitation instead of asserting a mode change that was not observed. This behavior is distinct from the exact ZIP mode policy and does not establish physical Android behavior.
