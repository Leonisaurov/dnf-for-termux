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

The plan fetches the signed indexes for main, X11, root, TUR stable, and glibc,
then verifies the signed SHA256 of each selected DEB before conversion. The
four selected records currently have no `Depends` or `Pre-Depends`, so this
small slice does not claim dependency-closure conversion:

| Source | Package | Signed version | DEB size | ABI |
| --- | --- | --- | ---: | --- |
| `termux-x11` | `xorg-fonts-alias` | `1.0.6` | 2,856 B | Bionic, all |
| `termux-root` | `authbind` | `2.2.0-1` | 14,456 B | Bionic, aarch64 |
| `termux-tur` | `hello-tur` | `0.3` | 2,308 B | Bionic, aarch64 |
| `termux-glibc` | `libltdl-glibc` | `2.6.2` | 824 B | glibc, aarch64 |

`termux-apt-source-canary.py` creates one output directory per source; the
canary workflow runs `mkrepo.sh` in each directory to create separate RPM
repodata trees, then uploads only an ephemeral artifact. It
does not sign with the production RPM key, publish Releases or Pages, or alter
the scheduled main-only repo workflow. The normal entry point is:

```bash
python3 scripts/termux-apt-source-canary.py \
  --arch aarch64 --work source-canary-work --out source-canary-out
```

Run `.github/workflows/termux-source-canary.yml` for the real conversion
canary. It runs only on explicit workflow dispatch. The existing converter
`termux-apt-to-rpm.py build` and scheduled repository producer remain main-only
until a wider dependency and package-file collision audit passes.

## Remaining scope

This proves signed index handling and conversion only for four dependency-free
packages. It does not convert all X11, root, TUR subcomponents, glibc, or the
Pacman mirrors; it does not establish an installable full multi-repo dependency
closure or runtime behavior. TUR continuous, multilib, hacking, nightly, and
on-device indexes were signature-verified and inventoried but not converted
here. Pacman inputs remain excluded until they show supported coverage beyond
the signed Debian sources.
