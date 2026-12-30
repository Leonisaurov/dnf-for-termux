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
