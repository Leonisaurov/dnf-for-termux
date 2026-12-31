# x86_64 catalog expansion preflight

## Scope and source

This is a nonrelease x86_64 qualification checkpoint on `qualify/x86-coinstall-persist-2026-12-29`. The input is the exact 519-row signed/current-converter state from run `52737445809`, head `fc46cf098d13d11aa0bbb94a10d63170da68a641`:

- state artifact `18236046186`, SHA-256 `edd652bcccb97b152791256214411c75ecf0f3279b1744f3ed9cf7fe94c3b1df`
- unsigned cache artifact `18234703892`, SHA-256 `a31d4f8866301fcec9d74a90e6c046f8c8cb0f59a1ae0ea0d51f72bb0a95b20f`
- signed RPM artifact `18236635147`, SHA-256 `aac955130f5c4e06d108e45da5806b35b59ce6ffebf20507bff7cfb6a457b622`
- signing fingerprint `7E81A764E5930CBA4CDA1520BAF5D01F94923ABA`

The next plan refreshed all ten authenticated x86_64 source indexes. It found 5,615 indexed records: 517 already-identical, 5,012 eligible-pending, 69 blocked, and 17 deferred. The prior state has 519 signed identities and 518 current exact cache keys; two old root identities are stale and one cached `libssh2 1.11.1-3` record is no longer root-resolvable because the signed source now selects `1.11.1-4`. That old row remains historical and was not relabeled.

## Bounded selector result

The selector reached its target of 200 new conversion identities within 4,364,384 bytes of marginal source DEBs. Its required D-Bus root adds one more identity, so it selected 201 new keys over the 519-row base (718 unique selected identities in 597 roots). This is a plan only: no conversion or package transaction occurred in the failed preflight run.

The scan verified the DEB directory metadata and stopped on an uncovered shared path:

```
/data/data/com.termux/files/usr/opt
  termux-main/opencl-vendor-driver 0.3-2 x86_64 0700
  termux-tur/djstub-cross 0.9-2-1 all 0755
```

This is a real signed-source mode conflict. `opencl-vendor-driver` is already part of the verified 519-row base and remains unchanged; the new exact `djstub-cross` root is excluded from this co-installable tranche. The policy was not relaxed. A first attempted exclusion of both identities was rejected because it overlapped the verified base; that attempt produced no conversion. The first scan file in state artifact `18270605618` has SHA-256 `e7c195fd49b71f90ed743ab4e03ebaba53ca4f7cc1a16b1c00a7286fe4a3adc9`; the enclosing artifact digest is `sha256:176b7f1c5e5f7cb1fb5a37c1ad9c7e3b5642aa605c06db6dcd765c86f2616cc9`.

## Other current holds

The exact `supertux-data` DEB remains held because it claims `share/games` as 0755 while the already-qualified `fortune` package claims 0700. No SuperTux install, X11 launch, or combined package claim is made. Its requested isolated executable/data lane and both transaction-order mode snapshots remain outstanding.

The prior pinned Termux Runtime PRoot D-Bus session test failed at AF_UNIX listen with `Permission denied` before `ListNames`. This expansion does not repeat that probe or weaken `--isolated=net`; D-Bus IPC is still unqualified.

## Provenance limits

No new RPM was converted, signed, or installed in run `52818660254`. The stale legacy source identity and the `/opt` policy gap were discovered and recorded before any build. The exact plan and state artifact are diagnostic only and have `release_eligible: false`.

The following exact scan (`52822106997`, state artifact `18271072726`, enclosing SHA-256 `a71d6c7b864941041c1571b20986d2863a47a6569ca6c26d49beef9f0542c829`) found 11 non-identical shared file payloads between `termux-main/libffi 3.8.3` and `termux-tur/libffi 3.4.2-1`, plus the corresponding `libffi-static 3.8.3` / `3.4.2-1` archive and libtool files. The scan JSON SHA-256 is `c188a72863a19c53ff597b524c3825ae83b729b5fb79884061f56a0d11382467`. The current policy now isolates the two exact TUR identities by signed DEB digest; the already-qualified main libffi files remain in the base. No signature, payload, or collision check was waived.

The following run, `52823517220` at head `eb43f5c518a963002a4b11e5efeb08d901aa8325`, passed signed index refresh, source conflict scan, all 200 conversion batches, and the x86 bootstrap directory-header gate. It failed during manifest assembly because the prior 519-row list was required wholesale; exact current-index evidence had already classified two rows as stale (`termux-main/libssh2 1.11.1-3` and `termux-main/7zip 26.06`). No signed staging artifact was uploaded. That attempt exposed stale historical rows and the need for a selected-closure-aware manifest gate.

## Run 52825798354: failed manifest assembly, outputs retained

At `c57dc20e59352415955b72a150bced2c93ba72b5`, source planning found 5,615 records: 517 identical to the signed source, 5,012 eligible, 69 blocked, and 17 deferred. It reported one stale prior identity, 518 exact prior cache keys, and one prior identity requiring conversion. The selected 598 dependency roots contained 717 unique identities: 517 exact cache reuse plus 200 new conversions. All 200 batches completed with zero failed batches; every produced RPM passed the x86 bootstrap-directory header gate.

Signing completed, but manifest assembly failed with `current signed prior identities missing from staged outputs: 1`. The gate incorrectly required all 518 current prior identities even though one was not referenced by any selected root closure. It had already computed the selected current-prior set separately, and later checks correctly require those selected identities. The prior 519 artifact remains unchanged. The new signed candidate is **not qualified**: source-manifest assembly did not complete and runtime tests were skipped. D-Bus IPC was not attempted, per the known PRoot `AF_UNIX listen: Permission denied` result.

The failure retained diagnostic state artifact `18272451451` (SHA-256 `63aa6ac3c7c74a13223ccc1ea1bc3051cd35849294dfd99a16a1c363508d2c81`), cache artifact `18272855720` (`3208f5642a722f6b2e70a1249182fbb5b7de0eddc51c101c24250fad198d5e33`), and signed RPM artifact `18273055407` (`8bfffde0cdb012a5a4ad2fe25787726e766b23b0f566f4777c75debf84b1b316`). The state checkpoint contains 717 exact package rows. These artifacts preserve useful bytes/evidence but the run status is failure and they do not replace a complete signed manifest or Bionic qualification.

The follow-up changed the manifest assertion to require only current prior identities referenced by the selected conversion keys, then separately record current-but-unselected and stale historical rows. Run `52827924692` passed the corrected selection accounting and completed all 200 conversion batches again, but a later status-print line raised `NameError: name 'expected' is not defined` after writing the unsigned source-manifest JSON. Its state (`18272902673`, `bc071484bb2cc946e5a78ba10c50900ec3fef694fb3d29f10269b1582a7d4aad`), cache (`18273082559`, `00b1646bf7e2bfcbb244b12af14e980b94818f75a6c404c731459a15a400cd00`), and signed-RPM output (`18271979231`, `2a01cf23bf6939adcb1ec26144e26e51f846ba6d22bec628792a7e54282cfa44`) were retained; runtime did not start. The print now uses the already defined prior identity set and a focused test rejects the undefined name. This second candidate also remains unqualified until a hosted run completes manifest signing, artifact integrity, and runtime gates.

## Run 52830581581: signed x86 tranche and Bionic consumer gate passed

At head `77bf83c1e3db28c9308f47dcef55e625f2c3af25`, the corrected workflow completed. The signed-index planner refreshed ten configured sources and accounted for 5,615 records: 517 already identical, 5,012 eligible, 69 blocked, 17 deferred. It selected 598 roots and 717 unique conversion identities: 517 exact prior cache reuse and 200 newly converted, with 200/200 batches complete and zero failures. The 519-row predecessor remains unchanged; one prior current identity was not selected and one (`termux-main/7zip 26.06`) was stale, both recorded as retained only in the predecessor. The 200 new records span the signed source set, including X11 and glibc.

The immutable signed staging bundle is artifact `18273068982`, wrapper SHA-256 `2b5ebd33d942741eeed83d2e9523c2d4d8c9e0050cc7c4d3838b046c2594959e`. The signed RPM-only archive is artifact `18273539295`, wrapper SHA-256 `c21fcad15330866e17c6624d6c1d5675d556f1006796253bff66d6ac980414d5`. I downloaded that archive through the connected GitHub artifact tool and independently verified its wrapper digest. It contains 717 RPMs and the signed source manifest. The manifest SHA-256 is `0f3da46a7a39b7b023b3cded892d3cd4d5a3721915172c7fe2e5a2cccc44b6f5`; its detached signature verifies locally against the included ephemeral public key, fingerprint `D1CCFC8F15ECB7341B3106004E56351CC55DEA67`. No private key was retained or included. The evidence archive is artifact `18274787487`, SHA-256 `e615814ea7fb0693e16e5fde47a9a14a93ca92900b7730e1d9620e7a1b077ef8`.

The actual consumer gate used the pinned qualified x86_64 Termux Runtime with native Bionic PRoot and `--isolated=net`. `dnf5 --version` returned DNF5 and libdnf5 `5.4.2.1`. Signed local-repository query returned `wakatime-cli-2.28.5-0.x86_64`. DNF installed and ran WakaTime (`2.28.5`), htop (`htop 3.5.3`), and GNU Hello (`hello (GNU Hello) 2.12.3`), then history undo removed each. The X11/glibc co-install and reverse-undo checks also passed. The 2,633-byte normalized NEVRA snapshots before and after these transactions match, SHA-256 `bfee7cb29c13d886ac3ee04756938ee4398d9aed704e3ccb089ee400bbb18948`. The four checked shared bootstrap directories retained their recorded owner/mode during install and undo. This is a native x86 Bionic PRoot result, not a physical Android device or enforcing MicroVM claim.

The D-Bus package transaction and `dbus-daemon --version` check passed; the exact daemon output was `D-Bus Message Bus Daemon 1.16.6`. `machine-id` was absent before install, created with SHA-256 `0b9f210223a70a7be50bbad016e4b460b2871c311b18f7130cbdfc31e06a30ac`, and persisted after history undo. The D-Bus RPM was no longer installed after undo and normalized NEVRAs returned to the same `bfee7cb2…` hash. D-Bus session `ListNames` was explicitly recorded as not run because the prior PRoot AF_UNIX listen failed with `Permission denied`; no socket-policy bypass or repeated probe was attempted.

The broad run kept SuperTux held: its exact `supertux-data` `share/games` mode claim conflicts with the previously qualified Fortune package. No SuperTux install, executable invocation, data link check, or two-order shared-mode test occurred in that run. A later isolated attempt is recorded below. No graphical Termux:X11 launch was attempted. The 69 blocked and 17 deferred records also remain outside this tranche, with their source reasons preserved. This is a substantial signed staging and Bionic transaction qualification, not a complete catalog or production release.

## Isolated SuperTux attempt: exact mode conflict and unresolved provider

The isolated workflow pins the requested `termux-x11/supertux-data` DEB identity to `0.7.0.2+really0.7.0.1`, architecture `all`, SHA-256 `93f3f550fc41905bce304be0c58cd075861419d36e20aa64c634a712ecd4eb4c`. It also resolved `termux-x11/supertux` at SHA-256 `87dc2a61bf1d10a9edb59ec4ab6b210ecf0a885e0b9aa4eaa4dc99899cd2b70e`. The bounded closure contained 141 signed-source package identities. The conversion ceiling was raised from 256 MiB after the signed resolver reported an exact 396,286,104-byte closure; the isolated plan remains capped at 160 packages and 512 MiB.

At run `52835822913`, head `6b52572d5ccb02ccc2761b09fcd955ad8e0d1ce1`, the exact signed data RPM and pinned Fortune RPM were inspected before staging. Their directory modes are `16877` (`040755`, displayed as 0755) and `16832` (`040700`, displayed as 0700) for `/data/data/com.termux/files/usr/share/games`. The ordinary `check-rpm-file-conflicts.py` rejected the combined RPM set with the expected exact conflict; the SuperTux-only closure passed the collision gate. The combined set was used only in a disposable Bionic PRoot fixture to observe transaction behavior, not considered safe for a normal catalog.

The runtime successfully verified the signed local repository and queried both exact SuperTux NEVRAs. DNF planned 102 packages and downloaded all 102 (`415.8 MiB` total, including `supertux-data` at `270.7 MiB`), then failed before applying the transaction:

```text
Transaction failed: Rpm transaction failed.
  - (vulkan-loader-generic or vulkan-loader-android) is needed by vulkan-loader-0.0.3-0.noarch
```

Thus no SuperTux package was installed, no binary/data execution check or history undo occurred, and the two Fortune install orders were not reached. The private qualification artifact `18274534422` (466,867,668 bytes; wrapper digest reported by GitHub metadata and upload log: `sha256:4dd744f22a3d94c8a18a78726e44af0dd8f228a80a789aaecb6c5b97b6aae079`) preserves the signed staged package set, source manifest and failure artifacts. An authorized `gh run download` attempt for this artifact returned `Forbidden`; it was not retried. The remote artifact metadata and job logs remain available.

The current x86 catalog intentionally excludes both conflicting Termux main packages: `vulkan-loader-generic` (`1.4.372`, source DEB digest `a3b5269a6f7298cad8e526ff952ab265c70e35934d1190fddaf15cde5b5c7cad`) and `vulkan-loader-android` (`30`, digest `02e37f844dc6bc4404bc8adcd479de6f1789742ac9bf447cb7c790a536a29ec8`). A bounded retry explicitly added only `vulkan-loader-generic` as a root and pinned that identity, but the source-canary workflow stopped before conversion with `source-canary: this canary slice intentionally converts optional sources only` (run `52836883784`, head `08285f7a8dd2629ed7fb558d4237a8b2eacf10e9`). Its artifact `18275622878` is 174 bytes and contains only the failure output. The main-source policy was not bypassed and neither Vulkan package was added to the broad catalog.

For completeness, the intermediate runs record the two bounded harness fixes: run `52834351284` reported the 396,286,104-byte closure over the prior 256 MiB cap; run `52835178650` reached signature validation but rejected the combined RPM header set at the exact mode conflict before runtime. They are not additional successful package tests.

The initial failure did not establish that the provider RPM was absent. The same signed 141-package closure included `vulkan-loader-generic-1.4.372-0.x86_64.rpm`, its RPM signature verified, and its signed primary metadata advertised `vulkan-loader-generic = 1.4.372-0` and `vulkan-loader-generic(x86-64) = 1.4.372-0`. DNF `repoquery --whatprovides vulkan-loader-generic` returned that package, while its normal SuperTux transaction still reported `(vulkan-loader-generic or vulkan-loader-android)` unsatisfied. Evidence points to rich-dependency handling/selection rather than a missing staged package; ordinary unpinned solver behavior remains unqualified.

Runs `52838055315` and `52839136495` were bounded diagnostics. The first stopped on incompatible `repoquery --requires` options; the second confirmed the generic provider was visible but `repoquery --requires vulkan-loader` did not expose its rich requirement. Run `52840330197` at `203a6793cd737d19b3860d6e4cacf9c01deabe53` completed source conversion, signed fixture setup, and pinned x86 Bionic PRoot setup. It explicitly requested `dnf5 install supertux vulkan-loader-generic`; the transaction completed with exit status 0, installing both `vulkan-loader-generic-1.4.372-0.x86_64` and `supertux-0.7.0.2+really0.7.0.1-0.x86_64`, plus `supertux-data`. It then failed at the harness's guessed executable path `/data/data/com.termux/files/usr/bin/supertux` (no such file; exit 127), before execution, undo, or Fortune-order checks. The run artifact `18278866175` is 466,892,286 bytes, upload-log ZIP SHA-256 `c88389709446d79ae55642fd1dc29071d8855c33c6e94aeb84bb787c663633ca`.

The concrete primary-metadata defect is in `scripts/mkrepo.sh`: `entry_from_dep()` split every dependency line at its first space, so the header string `(vulkan-loader-generic or vulkan-loader-android)` became the invalid RPM-MD name `(vulkan-loader-generic`. The signed XML from run `52840330197` showed this truncation, while DNF `repoquery --whatprovides vulkan-loader-generic` still returned the provider. Its explicit-provider transaction completed, installing the generic provider and SuperTux; the harness then failed because its guessed executable path was wrong. The generator now preserves a whole parenthesized rich expression as one XML-escaped `<rpm:entry name="…"/>`; five focused regression cases cover nested `or`/`and`/`if`, XML escaping, and simple versioned requirements/provides.

Run `52841881240`, head `9f2794a70a2c57fa695eafcb172f72c8f6a8f5e5`, passed the direct header-to-RPM-MD assertion. Signed primary XML contained the complete `(vulkan-loader-generic or vulkan-loader-android)` entry. In native x86_64 Bionic PRoot with the same 141-package closure and signature checks, an ordinary unpinned `dnf5 install supertux` selected and installed `vulkan-loader-generic-1.4.372-0.x86_64`; the RPM transaction completed with `0 elements failed`, and `rpm -q vulkan-loader-generic` confirmed the provider. This is direct evidence that preserving rich dependency metadata fixed provider selection. The run stopped afterward because the qualification harness's first executable pattern missed the actual package path; no SuperTux version command, history undo, or Fortune-order transaction occurred. Artifact `18278584039` is 466,893,083 bytes with GitHub/upload-log ZIP SHA-256 `7b3b97c4c117b2e11e2f2e48604b6ae3dfff33859a369ac3cd2ed84103f7f9bd`.

Run `52843393214`, head `194f9ff1e5886e52ca356658fb0a9ae25e4297c9`, again passed the header-to-metadata assertion and normal unpinned provider selection. It discovered and executed the real `/data/data/com.termux/files/usr/bin/supertux2`, producing `supertux2 v0.7.0.1`. It then failed at a guessed data directory `/share/games/supertux`; the actual data package path had not been read from its RPM file list. Its retained artifact `18279397227` is 466,894,725 bytes, digest `sha256:57ebfd5155c0bac76b4b3216987b7890d6dbe39f4db3708253f7cd89d8450174`.

Run `52844868015`, head `579fb6359cfdce3588617403e11ad8e5c6feb83f`, again had successful unpinned DNF provider selection, execution output `supertux2 v0.7.0.1`, and full data listing under `/data/data/com.termux/files/usr/share/games/supertux2`. It stopped because the first RPM-listed path under `share/games` was a directory, while the harness tested it as a regular file. Artifact `18278963270` is 467,401,734 bytes, digest `sha256:86ce5e8504d32432653f50f8d51548cf819e86a9794c81f8defdfa1c6689b0a4`.

Run `52845994357`, head `8bf0e2db9d75997b7e5a66fd2258569bad508380`, passed rich-dependency metadata, default provider selection, executable version (`supertux2 v0.7.0.1`), and data RPM manifest discovery. It stopped with exit 141 while the harness broke a pipe early during data-file selection; that is a test harness SIGPIPE, not an RPM transaction result. Artifact `18279917383` is 467,401,733 bytes, digest `sha256:10b4c85fe1a6590321f13adf87b23c9658f522eaeb3c2f8703964dd3a9b0cf93`.

The same runtime logs expose a real package integration limitation that is still unqualified: RPM reports `0 elements failed, 3 scripts failed`. `xdg-utils`'s postinstall tried `cpan File::MimeInfo` and got `cpan: command not found`; other scriptlets/triggers report missing `update-mime-database`, `gtk-update-icon-cache`, `gtk-query-immodules-3.0`, `glib-compile-schemas`, `gdk-pixbuf-query-loaders`, and `update-desktop-database`. These errors were not treated as clean installation evidence. The next run records the guest scriptlet `PATH`, checks whether each helper is an executable in its expected signed package, retains every scriptlet error, and keeps networking isolated. It will fail at the end if any RPM scriptlets failed, even if RPM itself returned zero. It does not invoke CPAN or relax network isolation.

The next push-triggered run now reads all data candidates before checking each file (avoiding early pipe closure), verifies SuperTux and its data with `rpm -V`, and continues through history undo and both Fortune transaction orders. Those order probes record a second-transaction rejection as an expected negative only if RPM NEVRA state stays exactly at the first-transaction snapshot and the output contains the known shared-directory conflict; after undo they require the original normalized RPM inventory. This retains the production file-conflict gate and makes no claim that the conflicting pair is ready for the normal catalog. The generated repository in these checks is signed with a short-lived qualification key and installed through a pinned native Bionic PRoot; it is not production publication. No graphical Termux:X11 launch is claimed.

Run `52847403135`, head `d986459e152df362420690f6f1a269df4b6ef857`, completed with failure in the actual native x86_64 Bionic PRoot runtime step. The primary-metadata check passed with the exact rich dependency `(vulkan-loader-generic or vulkan-loader-android)`, and ordinary unpinned DNF selected `vulkan-loader-generic-1.4.372-0.x86_64`. The install log reported `0 elements failed, 3 scripts failed`; the harness therefore does not count this as a clean transaction. It later ran `/data/data/com.termux/files/usr/bin/supertux2 --version`, which printed `supertux2 v0.7.0.1`.

The post-install diagnostic printed `scriptlet probe PATH=/data/data/com.termux/files/usr/bin`; all seven checked helpers (`glib-compile-schemas`, `gdk-pixbuf-query-loaders`, `update-mime-database`, `update-desktop-database`, `gtk-update-icon-cache`, `gtk-query-immodules-3.0`, and `cpan`) resolved there and were listed by their expected installed RPMs. This probe ran after the transaction, so it does not prove those commands were available in the environment of each earlier scriptlet. Earlier install-time output contains `command not found` for those helpers, including `cpan`. The evidence narrows the issue to execution-time availability/order or scriptlet environment, but does not yet distinguish the exact cause. No network access or CPAN invocation was added.

The job stopped before history undo or either Fortune order probe: `rpm -V supertux supertux-data` emitted `.....UG..` verification records, and the strict empty-output check failed. This records user/group metadata differences in the PRoot filesystem; it is not proof of payload-byte corruption, and rollback was not tested in this run. The failed job still uploaded the exact converted and signed fixture outputs as artifact `18281510625`, size `467,981,371` bytes, ZIP SHA-256 `bf38573c93eab9d623cc5610a4c87a87c11b9b3f488408bb8b9d70bfcd9ca42f`. The initial archive/metadata/repository checks passed; overall SuperTux runtime qualification remains red because scriptlets failed and rollback/order tests were not reached.

## Focused RPM scriptlet and rootless ownership probe

The first focused fixture run (`52849234381`) built two fixture RPMs but did not reach Bionic: the pinned PRoot native build reported `ERROR: libtalloc headers/library are missing`. The next run (`52849422063`) added that prerequisite and stopped at the same PRoot build boundary because the runner was missing `libtalloc-dev`/`pkg-config`. After adding both packages, focused run `52849691556` completed successfully on the exact pinned `proot-termux` commit `0317fa618432d7350f2f2d7a4bc941144cde5643`, using native x86_64 Bionic PRoot with `--isolated=net`. Both tiny fixture RPMs and `repomd.xml` were signed with an ephemeral test key; RPM and repository signature checks passed.

The fixture printed the real scriptlet child environment from inside `%post`:

```text
_install_script_path: /sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin
scriptlet-path=/sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin
scriptlet-id=uid=10001(u0_a1) gid=10001(u0_a1) ...
bare-helper=not-found
helper-executed
absolute-helper-status=0
scriptlet-owner=10001:10001:640:/data/data/com.termux/files/usr/tmp/dnf-scriptlet-owner-check
```

That directly confirms the missing helper cause: RPM uses `_install_script_path`, which omits Termux `PREFIX/bin`; the provider package was installed first and the helper was physically present, since its absolute invocation succeeded. The after-transaction SuperTux probe saw helper paths in ordinary shell `PATH`, but did not measure this scriptlet child environment. The runtime RPM macro search path includes `$PREFIX/lib/rpm/macros.d/macros.*`, so the narrow fix is a Termux-owned `%_install_script_path` macro that prepends `$PREFIX/bin` and keeps the existing system paths. The project RPM recipe was updated to install that macro as RPM revision 5; a local regression test verified its staged macro content. The subsequent guest macro probe and package build are documented below; neither establishes that the SuperTux closure scriptlets are now clean.

The same fixture gives the rootless ownership result. Its RPM header explicitly requested `root:root` with modes 0755 and 0640, while Bionic PRoot ran as Android application identity `u0_a1` (UID:GID `10001:10001`). Actual files were UID:GID `10001:10001` with the requested modes. `rpm -V` printed only `.....UG..` for those files; size, mode, digest, device, symlink and timestamp checks matched. This is the pinned rootless runtime mapping, not evidence of a file-content mismatch. We have not changed package owners or hidden the `UG` result. Normal release verification must report the root-header-to-current-app-UID mapping separately and continue checking payload bytes and modes; it must not call the stock `rpm -V` output clean.

The two-RPM DNF install and `history undo` completed, removed both fixture package rows, and `rpm --verifydb` passed. Probe artifact `18281661553` is 19,617 bytes with wrapper SHA-256 `6ee4b2817f29fd3fcb15dc1f5221232025b7a0f7fa0585627af7d6e4400634a3`. No full SuperTux transaction was repeated after this focused result. Therefore the rich-dependency fix is verified, the scriptlet PATH root cause is verified and its package-recipe remedy is implemented but not runtime-qualified, and SuperTux rollback plus Fortune-order behavior remain unverified on the fixed scriptlet environment. No graphical launch or physical Android device was tested.

### Revision-5 RPM scriptlet macro qualification

At commit `0a3bfd4cea9f7140e8bb2759412e1419a331cefc`, focused CI run
`52851280678` passed on the exact pinned native x86_64 Bionic Termux Runtime
PRoot backend (`proot-termux` `0317fa618432d7350f2f2d7a4bc941144cde5643`,
network isolated). The guest's stock RPM evaluated `_install_script_path` as
`/sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin`. After writing the candidate
macro in the disposable guest, `rpm --eval` returned
`/data/data/com.termux/files/usr/bin:/sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin`.
The signed fixture's actual `%post` saw that exact child PATH, resolved
`dnf-scriptlet-probe-helper` by bare name, and ran it; the absolute invocation
also ran. Both package signatures and the signed repository metadata verified.
The DNF transaction and `history undo` completed; both fixture RPM rows were
removed and `rpm --verifydb` passed. Evidence artifact `18282960397` has ZIP
SHA-256 `d229ce8b59d140bd60b3d775510518e9fd893951a6a6d7fe616b440ef3bf47d2`.

The fixture deliberately requested `root:root`, modes 0755 and 0640. Under
rootless PRoot it ran as UID:GID `10001:10001`; actual installed payload hashes,
sizes and modes matched the fixture. `rpm -V` printed `.....UG..` for each file,
which is the root-header owner/group projection, not a clean `rpm -V` result.
The test separately asserted those two fields equal the current runtime UID/GID
and did not mask the verifier output.

The actual x86_64 native Termux package build for recipe RPM `4.18.1-5` passed
in run `52851863324`, at branch head `96d8025`. It used the normal Termux
`build-package.sh -I -C -a x86_64 rpm` path against pinned
`termux-packages` commit `14b4cf094b98f44f4c012102c31660788d268760`. The package
SHA-256 is
`00472bedc21b61477270c3a73c0084e3a6f9b4fb6b196e1e6ea13e86daeefadc`; the
qualification artifact `18282144842` has ZIP SHA-256
`d7aee6272d351ddccf95ddc86f5dbd11fe374229782683efa0434d4b1c01e7f3`. The build
extracted the actual x86_64 package and asserted that it contains the exact
macro line above. This is an unsigned native Termux `.pkg.tar.xz` build
artifact: it has not been converted into the project's signed RPM repository
format, installed as an RPM in Bionic, or used to qualify a refreshed bootstrap.
An attempted supported CLI download of this newly generated artifact was
denied by the artifact blob endpoint (`403 Forbidden`); it was not retried.

The first build attempt, run `52851742270`, stopped before build because
installing Ubuntu `docker.io` conflicted with the runner's existing
`containerd.io`. The follow-up reused the hosted Docker daemon and passed. No
production key, publish job, or release path was involved.

The xdg-utils issue remains an independent SuperTux blocker. The exact signed
Termux x11 package `xdg-utils 1.2.1-2` has SHA-256
`1387044bea3f354a9ff04c1c3455cc9bbba67a6f575b880cc7c9b3bf5658fd0c`; its
postinst executes `cpan -Ti File::MimeInfo`. The signed main/x11 package indexes
checked for this qualification did not contain a `perl-file-mimeinfo` provider.
Network access must remain isolated, so this scriptlet is not counted as
successful. SuperTux's full scriptlet and undo gate remains unqualified until
that source-side dependency/postinstall behavior is resolved.

### Revision-5 package-install boundary and retained failure evidence

The follow-up run `52895553943` at head `bf5a198` rebuilt the exact x86_64
Debian package and uploaded it before runtime qualification. Package SHA-256:
`d1cbd8a2db488ec3ef5444440a86b00c828cfe45ceb89ed904ddc988898abc44`; package
artifact `18300698521`, ZIP SHA-256
`84d9af53de682dcb966c667a48be54fc972d45e6df51d73dc739fad3e150231f`. The
failure evidence artifact `18300569194` has ZIP SHA-256
`0c259ed5e3fdd5d9ef1e8b68269b9d16510dd4fa8bfdbefa3089c91d8c71e532`.

Run `52895553943` built the package, preserved it and provenance, then used the
pinned x86_64 Bionic PRoot guest. `dpkg -i` unpacked RPM 4.18.1-5 but returned
exit 1 and left it unconfigured because the fresh RPM bootstrap's dpkg database
does not mark these already-present runtime packages as installed: `file`,
`libandroid-spawn`, `libarchive`, `lua54`, `libpopt`, and `libsqlite`. This is a
package-manager database boundary, not a missing ELF library diagnosis. No
force flags, fabricated dpkg status, or production sources were used. The
workflow retained both artifacts and the failure log; subsequent macro/DNF
fixture checks were correctly skipped. The prior guest macro probe still
proves the macro behavior when loaded, and the package build proves the
revision-5 native DEB contains it, but this run does not prove actual package
installation into the DNF bootstrap or post-install scriptlets from the
packaged macro.

The next correct integration point is the existing signed-source/bootstrap
conversion path: bind the locally built DEB's source-build provenance, create a
separate disposable test-signed RPM through the project's supported package
conversion process with exact dependency metadata, install it through DNF in a
fresh bootstrap, and verify baseline files plus macro behavior. Alternatively,
qualify a complete signed APT dependency closure in the guest dpkg database only
after proving exact source package bytes and unchanged baseline payloads. Do
not mark the bootstrap's preexisting RPM packages as dpkg-installed by hand.
