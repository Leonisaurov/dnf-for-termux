# ARM64 signed provider and runtime qualification checkpoint

This checkpoint records the provider findings used to choose the next bounded
runtime gate. It is not a claim that all 1,199 package closures install.

## Authenticated scope

The new signed tranche is artifact `18444247082` from run `53244672260`, outer
digest `sha256:0cda72de29c968d838372c6daafdacdec8a81b90bc0a69fe38acb69e7b5d7b8f`.
Its verification record reports 211 distinct new signed RPMs, 211 RPM
signatures checked, eight signed repodata sources, and a full exact-union
manifest of 1,199 rows (988 prior plus 211 new). The runtime evidence archive
for run `53263512651` is artifact `18451568941`, ZIP SHA-256
`88f871f6a20dce91eeddf24c208c34ecabdde5db7976708b78eeeaa9ec42a2e4`.

The runtime candidate pool is 37 exact source identities across `termux-main`
(29), `termux-tur` (5), `termux-x11` (2), and `termux-root` (1). The added
`audit_arm64_candidate_plans.py` checks every candidate's source identity,
signed filename, signer, size, and RPM digest against the 1,199-row manifest
and the downloaded signed RPM bytes before asking DNF for an install-only
plan. Each plan has a 25 second timeout and its raw output is retained. DNF is
the authority for RPM Provides, EVR comparisons, rich alternatives,
architecture, and installed RPMDB ownership; package-name matches in the
source manifest are reported only as leads, never as proof of a provider.

## Observed provider results

The retained DNF plan for `edbrowse-3.8.19-1.aarch64` failed closed because
neither `quickjs-ng` nor `unixodbc` had a usable provider in the enabled
authenticated repositories and installed RPMDB. The plan for
`flex-2.7.31-0.aarch64` failed closed because no `m4` provider was available.
These are genuine closure blockers; no `--skip-broken`, `--nodeps`, signature
relaxation, or dependency substitution was used.

The same runtime did complete `fribidi-1.0.18-0.aarch64` from `termux-main`:
the exact signed RPM digest was
`82b91d870b488207005aa338619b7f7931ecebdccfde6566064249c400edc9aa`, its source
DEB digest was
`6d9a4f6403a1450d22514dc7dc4de2b2358bec28afbce4576e37a3b224beae4b`, and the
test signer fingerprint was
`6F4108E564E0CA98A76A9052B66DC1122C4A24B5`. `fribidi --version` returned GNU
FriBidi 1.0.18. DNF history undo succeeded and the sorted RPM NEVRA inventory
matched before and after with SHA-256
`7f73d715f5caf630b38204abdb02a46db247bec5d6d60a06f06d1e6e519d311d`.

## Limits

The prior 988 rows are retained as signed identity records in the union, but
their full RPM headers were not all re-read in this bounded runtime job. The
new plan audit covers the 37 exact candidate identities, not every possible
dependency edge among all 1,199 rows. The DNF plans do use the authenticated
local tranche repositories and current bootstrap RPMDB. The runtime was native
ARM64 Termux Runtime PRoot; no physical phone or SELinux-enforcing MicroVM
claim is made. Initial test-key enrollment produced warnings, followed by a
successful verification recheck with zero signature errors; signature checks
remained enabled.
