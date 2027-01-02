# ARM64 provider-plan audit run 53266705608

## Result

Commit `e246d3d0ef8af76f3074b2b6fea78c18438a432f` ran the native ARM64
Termux Runtime PRoot workflow against the pinned 211-RPM signed tranche
(`18444247082`, SHA-256
`0cda72de29c968d838372c6daafdacdec8a81b90bc0a69fe38acb69e7b5d7b8f`). The
bootstrap, outer artifact digests, tranche verification, prior signed pcre
dependency, runtime provisioning, local repository generation, and key import
steps completed successfully.

The bounded audit step ran the local four-test provider parser suite and
checked the 37 exact candidate records against the signed 1,199-row union and
signed RPM bytes before DNF plan calls. It then exited 1 with:

```text
candidate dependency audit failed: required representative candidate 'fzf' lacks a safe exact install-only DNF plan
```

No fzf installation, execution, or rollback ran in this job; later canary
steps were skipped. This message does not say whether the reason was an
already-installed fzf, unresolved solver edge, timeout, or ambiguous plan.

## Evidence retention boundary

The `always()` upload step succeeded and retained artifact `18453691743`,
named `dnf-arm64-next-runtime-53266705608`, ZIP SHA-256
`7be4fe44d6c25c14b9a1802e250c3d7f5700019eedd9380cb98c6a18f0018caa`. The
artifact contains the raw per-candidate plans and `provider-plan-audit.json`.
The retention step itself was marked failed after uploading because its final
checksum command tried to pass the nested `arm64-provider-plan-audit/`
directory to `sha256sum *`:

```text
sha256sum: arm64-provider-plan-audit: Is a directory
```

An authorized `gh run download 53266705608 --name
dnf-arm64-next-runtime-53266705608` request returned HTTP 403 Forbidden in this
environment. That artifact was not retried through another route, so the
specific fzf plan transcript remains unread here. The workflow run itself is
red; the artifact upload is green. No package or trust gate was weakened.

A later targeted diagnostic, run `53268851393` at commit
`7010d81c071a47b2c8c5e6686a2b44c9aa5260db`, matched the fzf identity against
the signed union and package bytes, then exhausted its 25 second DNF plan
timeout. Its logged summary was `candidate_records=1`, `accepted_install_only=[]`,
`blocked=[]`, `preinstalled=[]`, and `timeouts=[fzf]`. No fzf transaction ran.
The recursive evidence checksum fix worked and the diagnostic artifact
`18453828399` uploaded successfully (SHA-256
`1a54fcffa29c2abf30be43be1fb6c2ea772c678bd44c025583bf02a000c353dc`). The next
bounded diagnostic raises only this exact fzf plan timeout to 120 seconds; it
does not repeat the 37-candidate scan.

That targeted retry completed as run `53269205703`, job `164965655771`, at
commit `214450bab6626c64c40e3d62ec4d98a6c7f11338`. The DNF plan again timed
out, this time at 120 seconds. Its emitted summary had one exact candidate,
zero accepted plans, zero provider errors, zero preinstalled records, and one
timeout for fzf. The package was not installed. Evidence artifact
`18453902127` uploaded successfully with SHA-256
`5e8b53d0f4d8f4b490faa9a2a4bff207e6f7868bc9437508eaf61e65d5ecfbd1`; recursive
checksums and evidence retention passed. No further fzf plan retry is queued.

## Next safe checkpoint

Read the retained provider summary through an authorized route before changing
candidate choice or dependency policy. Repair the recursive evidence checksum
generation so a directory of retained plan files does not turn evidence
retention red. Keep `edbrowse` (`quickjs-ng`, `unixodbc`) and `flex` (`m4`)
classified as unresolved until source/provider metadata or a later authenticated
DNF plan proves otherwise. Do not count this run as an fzf runtime transaction.
