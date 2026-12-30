# x86 base overlap inventory and cold repository trust

This qualification is on the dedicated branch `qualify/x86-coinstall-persist-2026-12-29`.
It is inventory/trust evidence only; it does not register DPKG packages in RPMDB,
modify guest files, or claim equivalence between an installed DPKG payload and a
candidate RPM payload.

## Exact inputs and run

- Code head: `6fe69c8617830aea5bdcd2a31315bb54f03a8a7c`.
- Workflow run: `52720374801`, job `163164354389`, conclusion `success`.
- Artifact: `18228680388`, wrapper SHA256
  `92887981a266762e9e5e885dece026e878f1ef06b8bb565c37d9ab1965500b22`.
- Runtime: pinned `proot-termux` commit
  `0317fa618432d7350f2f2d7a4bc941144cde5643`, Termux x86_64 Bionic PRoot.
- Bootstrap input: artifact `18108929644`, wrapper SHA256
  `1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`, inner
  bootstrap SHA256
  `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`, RPMDB
  SHA256 `5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac`.
- Historical catalog: 319 signed identity rows, manifest SHA256
  `dce272dddb3797ceab6d5650b3a940f4b7f487f706914d3d7abbdcbb5bfb71c1`, signer
  `A7D91AADCFCDAE25D636B997B05DAAA44F6431AA`.
- Current signed source metadata: 10/10 configured x86_64 indexes verified
  with their configured Termux keys; exact InRelease and Packages digests are
  retained in the artifact.

## Inventory result

The corrected run joined 86 guest DPKG package records and 6,084 DPKG file rows
against 106 RPM records and 9,133 RPM-owned paths. It classified 9 installed
packages as candidates for exact payload validation, 59 as same-name packages
already in RPMDB, and 18 as signed-source version or architecture drift. These
are identity and path-inventory classifications only. All rows keep
`payload_equivalence_verified=false`; no DPKG package was registered from this
inventory. The separate exact libmd preflight remains the only overlap
registration canary previously qualified; the libbsd absence negative remains
separate evidence.

The first run, `52719955124`, produced an artifact with zero DPKG file rows due
to shell expansion in the nested `dpkg-query` format string. Its overlap table
is invalid and must not be used. The quoting was corrected and a nonempty-file
assertion added before the successful run above. The first run's independent
repository-trust observations are retained, and the same checks passed again
in the corrected run.

## Repository trust

The first `dnf5 makecache` against a fresh cache emitted `Bad GPG signature`,
then used the repository's configured `gpgkey` to import the exact key
`D6C01EB630087434939BB01F5911392F0F9E236F`. DNF reported “The key was
successfully imported” and “Metadata cache created.” After `clean metadata`, a
fresh refresh passed without the signature warning. This is the project's
supported `repo_gpgcheck` key-import trigger; it is not a warning-free first
request.

With `gpgcheck=1`, `repo_gpgcheck=1`, and `skip_if_unavailable=0` unchanged,
appending a valid XML comment to `repomd.xml` while retaining its original
signature was rejected with nonzero status and `repomd.xml GPG signature
verification error: Bad GPG signature`. Replacing the configured `gpgkey`
with the unrelated official Termux main key (fingerprint
`CC72CF8BA7DBFA0182877D045A897D96E57CF20C`) was also rejected with nonzero
status and the same signature error. No verification switch was disabled.

## Remaining qualification

The nine identity candidates still require a named package selection and
payload-level comparison against its exact current signed DEB before any RPM
baseline registration. Inventory results alone do not establish exact file
bytes, symlink targets, ownership, mode, or a safe registration decision. The
workflow did not install a second base-overlap package. This artifact is not a
production bootstrap or release artifact.
