# Signed optional-source conversion slice

This bounded canary starts at `c485888692e29b08681c48f1b340ff61f05d485f`.
It reads the source registry at
`Leonisaurov/termux-nix@0e6b689d757985cc84cf03f33d6fa2ef6a730006` and records
the current signed index identities in
[`source-inventory-2026-12-28.json`](source-inventory-2026-12-28.json).
That registry declares 10 Debian/APT sources and 8 Pacman mirrors. All 10
Debian sources are signed and `sync=true`; the Pacman mirrors are `sync=false`
and described there as redundant or third-party. Pacman is not used because no
coverage gap has been demonstrated. The `termux-pacman-cgct` source is
`linux-host` and x86_64-only, outside the Termux Android target.

## Source identity and policy

| Source | Distribution/component | ABI | Priority | Trust / fingerprint | Enabled by default |
| --- | --- | --- | ---: | --- | --- |
| `termux-main` | `stable/main` | Bionic | 100 | official / `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` | yes |
| `termux-x11` | `x11/main` | Bionic | 90 | official / `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` | no |
| `termux-glibc` | `glibc/stable` | glibc | 85 | official / `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` | no |
| `termux-root` | `root/stable` | Bionic | 80 | official / `CC72CF8BA7DBFA0182877D045A897D96E57CF20C` | no |
| `termux-tur` | `tur-packages/tur` | Bionic | 70 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |
| `termux-tur-on-device` | `tur-packages/tur-on-device` | Bionic | 68 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |
| `termux-tur-continuous` | `tur-packages/tur-continuous` | Bionic | 66 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |
| `termux-tur-multilib` | `tur-packages/tur-multilib` | Bionic | 65 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |
| `termux-tur-hacking` | `tur-packages/tur-hacking` | Bionic | 64 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |
| `termux-tur-nightly` | `tur-packages/tur-nightly` | Bionic | 63 | community / `43EEC3A2934343315717FF6F6A5C550C260667D1` | no |

The current registry has no `dimus` source or component. “Debian” is the
package format for the listed APT sources, not another repository name.
`termux-glibc` only permits cross-ABI dependencies on the explicitly listed
`bash` and `resolv-conf`; all other dependencies must resolve inside glibc.
The canary keeps Bionic and glibc outputs separate and does not resolve package
dependencies across ABI boundaries.

Both architectures were audited with `repo-sources.py fetch-all --all` from
the referenced Termux Nix checkout. GPG signatures and source-pinned primary
fingerprints passed; each Packages index matched its signed index digest.
There are 17 configured/verified sources on aarch64 (CGCT is not declared for
that architecture) and 18 on x86_64. Signed Debian indexes contain 5,424
aarch64 and 5,413 x86_64 package names. They have 162 and 154 names appearing
in multiple sources; 158 and 150 of those groups have distinct version/ABI
candidates. The inventory JSON retains the per-source/component/architecture
index hashes, snapshot IDs, signature identities, and counts. Main priority is
kept above optional Bionic sources; different source RPMs are never written
into one package directory.

## Actual conversion slice

The follow-up plan fetches every signed index permitted by the selected
sources' `allowed_dependencies`, then verifies the signed SHA256 of each DEB.
The planner understands Debian alternatives, architecture restrictions,
versioned `Provides`, and exact version operators. It chooses the highest
priority eligible source, keeps Bionic and glibc dependencies isolated, and
fails closed on unparseable relations, missing candidates, and equal-priority
same-version checksum conflicts. It does not choose Pacman packages.

The seed set includes the earlier X11, root, TUR stable, and glibc records plus
one bounded candidate from each remaining TUR component:

| Source | Package | Signed version | DEB size | ABI |
| --- | --- | --- | ---: | --- |
| `termux-x11` | `xorg-fonts-alias` | `1.0.6` | 2,856 B | Bionic, all |
| `termux-root` | `authbind` | `2.2.0-1` | 14,456 B | Bionic, aarch64 |
| `termux-tur` | `hello-tur` | `0.3` | 2,308 B | Bionic, aarch64 |
| `termux-glibc` | `libltdl-glibc` | `2.6.2` | 824 B | glibc, aarch64 |
| `termux-tur-continuous` | `hello-tur-continuous` | `0.1` | 2,240 B | Bionic, aarch64 |
| `termux-tur-multilib` | `bin32-iconv` | `1.17` | 10,300 B | Bionic, aarch64 |
| `termux-tur-on-device` | `hello-tur-on-device` | `1:0.1-2` | 2,260 B | Bionic, aarch64 |
| `termux-tur-hacking` | `nbtscan` | `1.7.2` | 13,016 B | Bionic, aarch64 |
| `termux-tur-nightly` | `hello-tur-nightly` | `0.1` | 2,328 B | Bionic, aarch64 |

The multilib seed has the exact dependency `lib32-libiconv (= 1.17)`; the
closure includes that same-source package (579,796 B from the signed index).
The other four TUR subcomponent seeds are dependency-free smoke conversions.
This is a source-coverage slice, not a complete conversion of any TUR catalog.
The plan caps this canary at 12 RPMs and 1 MiB of selected DEBs; the current
closure is 10 RPMs and 630,384 signed DEB bytes.

The first archived artifact exposed a manifest bug: its 10 recorded RPM hashes
were taken before signing and all 10 differed from the final signed RPMs. The
consumer-gate branch renames those to `rpm_sha256_unsigned`, computes
`rpm_sha256_signed` after `rpm --addsign`, checks every final RPM against the
manifest, and signs `source-manifest.json` with the ephemeral key.

`termux-apt-source-canary.py` creates one output directory per source; the
canary workflow runs `mkrepo.sh` in each directory to create separate RPM
repodata trees, signs staged RPMs and detached `repomd.xml.asc` files with an
ephemeral runner-only fixture key, verifies those signatures, then uploads
only a short-lived artifact. It does not use production RPM secrets, publish
Releases or Pages, or alter
the scheduled main-only repo workflow. The normal entry point is:

```bash
python3 scripts/termux-apt-source-canary.py \
  --arch aarch64 --work source-canary-work --out source-canary-out
```

Run `.github/workflows/termux-source-canary.yml` for the real conversion
canary. It runs on the dedicated branch push or explicit workflow dispatch.
The existing converter
`termux-apt-to-rpm.py build` and scheduled repository producer remain main-only
until a wider dependency and package-file collision audit passes.

The consumer gate also checks the real RPM `Requires` and `Provides` for the
multilib pair, confirms the on-device package retains epoch 1, and runs host
DNF against a disposable installroot and only the signed staged multilib repo.
DNF verifies repository metadata and package signatures and performs a
download-only dependency transaction; it never executes Bionic payloads.

## Remaining scope

This qualifies one small dependency closure and one bounded conversion from
each of the five TUR subcomponents. The closure checker rejects selected
version, architecture, source, and ABI conflicts and reports ambiguous
providers; it is not a global solver for all catalog combinations. It does not
convert the full X11, root, TUR, or glibc catalogs, establish a complete
multi-repo transaction, or prove Termux runtime behavior. Pacman inputs remain
excluded until they show supported coverage beyond the signed Debian sources.
