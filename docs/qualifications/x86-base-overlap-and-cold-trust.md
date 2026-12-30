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

## Second exact base overlap and trust result

The current-index qualification is code head
`1b0b14d3c504f8cf3a8f392851a5d2c7d5ec7d2c`, workflow run `52722692934`, job
`163172155961` (`success`). Artifact `18229595399` has wrapper SHA256
`06901926a7f728beed184abbc35b301a0eb4327837269a3ee7c1526f08b53b45`.
It contains the collected guest inventory, signed index snapshots, source DEB,
signed test RPM, public key, planner report, cold-trust outputs, and before / after
path and RPM owner snapshots.

All 10 configured x86_64 signed indexes verified. The second package selected
from that inventory was the already-installed DPKG identity `termux-licenses`
`2.2`, architecture `all`; source `termux-main` was signed by
`CC72CF8BA7DBFA0182877D045A897D96E57CF20C`. The exact current DEB SHA256 is
`a3265cd1cf7d04754f2fb683eaf5b21918263792fd714457127900c1d6d9bcd9`; its
signed Packages index SHA256 is
`7f3bfef3269625a652f7de0c322a91ec023cda4e03e31b71eb1b52959c95f199`, and
InRelease SHA256 is
`c0d789ddb36ba01cc9f1b919603c7a30db71f0fe9dbd175a0a9a432e9cddcd5a`.
The DEB was fetched from that current signed index and rechecked for exact size
and digest before conversion. Converter SHA256:
`f1a4433fbdd7e2b567f35d73df77d5b974e021e0268b916eed9147ca9d3f4841`.

The separately signed qualification RPM is
`termux-licenses-0:2.2-0.noarch`, SHA256
`29756748e426d7ef3126f748dab22b022bc75b8596ca6540c0a1a9f13542f95d`.
Its one-day test signer fingerprint is
`F1AABBC7DEC7CEBC4F6DD330F0A09ED8A103496A`; only the public key is retained in
the artifact. The isolated RPM database verified the RPM digest and signature.
The read-only planner found exact source identity, DPKG status, all 40 RPM
payload paths and bytes/types/symlinks/modes/ownership, with eight real implicit
directory ancestors. It reported `eligible`, zero errors, and
`writes_performed: false`. This is payload-level evidence for this one package;
it does not upgrade the identity inventory into a blanket equivalence claim.

A separate disposable guest `rpm --justdb --noscripts` registration recorded
`termux-licenses-0:2.2-0.noarch`, then the matching database-only erase removed
that record. Before and after normalized NEVRA files compare equal; full payload
path snapshots and RPM owner snapshots compare equal. The DPKG-owned files were
never installed or overwritten by RPM. This is an RPMDB registration/undo canary,
not a real package replacement transaction.

For cold repository trust, the test RPM repository kept `gpgcheck=1`,
`repo_gpgcheck=1`, and `skip_if_unavailable=0`, with the candidate artifact's
pinned test key `D6C01EB630087434939BB01F5911392F0F9E236F` configured through
`gpgkey`. On first contact, DNF logged a bad-signature trigger, imported the
configured exact key, then created metadata; after metadata cleanup a fresh
refresh succeeded. Therefore this proves the supported configured-key import
path, but not a warning-free first request. A `repomd.xml` changed while keeping
its original detached signature was rejected (exit 1). Configuring the unrelated
official Termux main key `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` was also
rejected (exit 1). The source check and RPM check remained enabled throughout.

A preceding attempt, run `52721995711`, correctly stopped when the historical
candidate RPM's signed Packages-index pin differed from the current live signed
index. This successful run rebuilt only `termux-licenses` from the exact DEB
above; it did not weaken the provenance check or rebuild any other catalog rows.
The DNF runtime here was native x86_64 Termux Runtime PRoot Bionic, not a
physical Android device or an SELinux-enforcing MicroVM. No production key,
release, or repository publication was used.

## No-write negative control

The earlier source-derived planner/runtime run on this branch, commit
`a66d99e627ce26e21e05493aac11866ba634ec3b`, workflow `52716885901`, job
`163152660896`, artifact `18225923553` (wrapper SHA256
`c900262fda8b3d1ea6d1dd71b0c534bf68d3e25df2117c8bb2b3dc67393475c9`), supplies
the negative control. The exact signed `libbsd 0.12.2-0 x86_64` candidate's 269
payload paths were all absent from DPKG and RPM ownership. The planner returned
`no_base_overlap`, `registration_allowed=false`, and `writes_performed=false`;
the workflow asserted that no `rpm --justdb` registration was run. In that same
run, distinct `libmd 1.3.0 x86_64` matched 132 paths and was separately eligible.
Together with the `termux-licenses` overlap above, this demonstrates distinct
exact-overlap, absent-package no-write, and exact-registration cases. The
`no_base_overlap` result is not proof that absent payload bytes are equivalent
or safe to install; it only blocks a baseline registration.
