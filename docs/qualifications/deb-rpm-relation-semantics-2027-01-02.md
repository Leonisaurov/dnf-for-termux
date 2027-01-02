# Debian-to-RPM relation semantics qualification

## Scope

This is a synthetic unit qualification of `scripts/termux-apt-to-rpm.py` on
`qualify/deb-rpm-versioned-provides-2027-01-02`. It uses no downloaded or
signed catalog DEBs and makes no catalog-coverage claim. No RPM executable or
RPM spec parser is installed in this workspace, so native solver behavior was
not exercised.

## Reproduced versioned-Provides defect

Before the fix, closure resolution checked a versioned dependency against the
declared virtual version in `Provides`, then incorrectly checked it a second
time against the concrete provider package's own `Version`. The fixture
`consumer Depends: virtual-api (>= 2.0-1)` with
`concrete-provider Version: 1.0-1, Provides: virtual-api (= 2.1-1)` failed
with `cannot resolve Depends`, even though Debian's versioned virtual
provision satisfies the request. The inverse negative is retained:
`concrete-provider Version: 9.0-1, Provides: virtual-api (= 1.9-1)` must not
satisfy `virtual-api (>= 2.0-1)`.

`candidates_for_atom()` now returns an exact package only after comparing its
own NEVRA; virtual providers are returned based on the version declared in
their `Provides` field, using Debian's `dpkg --compare-versions`. Epoch cases
are covered. `rpm_relation_groups()` keeps the provided relation and epoch in
the emitted RPM dependency expression. Pre-Depends uses the same resolver and
the spec path continues to emit it as `Requires(pre)`.

## Other relation checks in this slice

- Alternatives remain an RPM rich `or` expression.
- `:native` and target-matching `:arm64`/`:amd64` qualifiers are target-local.
  `:any` fails closed because `Multi-Arch` provider compatibility is not
  validated here; nonmatching explicit architecture qualifiers also fail
  closed instead of being silently stripped.
- Debian architecture restriction aliases now recognize `arm64` for the
  `aarch64` target and `amd64` for `x86_64`.
- Negated restrictions are evaluated against the target alias set. A relation
  excluded for the target is skipped, while a relation with an applicable but
  unresolved alternative still fails closure resolution. `any`, `linux-any`,
  and other wildcard architecture restrictions fail closed because the target
  matcher does not implement Debian's wildcard architecture vocabulary.
  Build-profile terms such as `<!nocheck>` also fail closed; they require the
  source build profile, which is not represented by this runtime converter.
- Exact package names are preferred when they satisfy an alternative. A
  versioned dependency can only use a virtual provider with an explicit
  versioned `Provides`; an unversioned dependency can use either. The
  dependency decision uses `dpkg --compare-versions`, including epoch,
  upstream version, Debian revision, and tilde ordering. The RPM EVR formatter
  preserves epoch and release and maps upstream hyphens to RPM caret syntax.
  Actual RPM ordering equivalence remains unverified because RPM tooling is
  unavailable in this workspace.
- Conflicts and Breaks are still rendered as RPM Conflicts. This is a
  conservative/coarser mapping and is not claimed to reproduce every dpkg
  unpack/configure lifecycle nuance.
- Debian Replaces is no longer emitted as RPM Obsoletes. `Replaces` can grant
  file takeover without removing the named package, while RPM Obsoletes can
  schedule package removal. The translator now rejects Replaces until an
  explicit safe policy exists. Architecture-excluded Replaces entries are
  ignored for the target; applicable entries remain rejected. This prevents
  an amd64-only Replaces relation from rejecting an aarch64 conversion, without
  mapping an applicable file-takeover permission to package removal.

## Historical inventory estimate

Without fetching anything, 29 distinct locally present DEB byte streams
matched SHA256 values in existing files named `source-manifest-signed.json`.
This local comparison did not independently reverify each snapshot's detached
signature during this slice.
Four had nonempty `Replaces`: `dbus 1.16.6` (`dbus-dev`), `libelf 0.197`
(`libelf-dev`), `libunbound 1.26.3-1` (`unbound (<< 1.17.1-1)`), and
`libblkid-glibc 2.42.1` (`util-linux-glibc (<< 2.38.1-1)`). This is a bounded
local historical estimate, not a current catalog count or proof those four
relations are safe to translate. The conservative policy would reject each
for x86_64. The source controls remain available for a future explicit
ownership/transition policy; `Replaces` must not be rewritten as `Obsoletes`.

## Verification

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_deb_rpm_versioned_provides -v
```

The focused relation module has 19 passing tests. The combined existing
converter/planner/bootstrap suites have 93 passing tests. Cases include the
prior failure and inverse negative, named package versus virtual alternative,
versioned/unversioned Provides, epoch/upstream hyphen/revision/tildes,
Pre-Depends, rich alternatives, architecture aliases/negation/wildcards,
build-profile fail-closed behavior, non-applicable versus applicable
Replaces, and explicit Conflicts/Breaks rendering. Those tests alone do not
cover an authenticated catalog or Termux/Bionic runtime; the hosted native
solver evidence is recorded below.

## Native RPM/DNF5 solver fixture

Hosted run `53278089625`, job `164994210092`, passed on Fedora 45 using RPM
6.1.0, DNF5/libdnf5 5.4.6.0. It builds disposable RPMs from the emitted
relation forms, signs the RPMs and `repomd.xml` with an ephemeral test key,
imports that key into isolated RPM databases, and runs DNF5 against temporary
installroots with `gpgcheck=1` and `repo_gpgcheck=1`.

- An exact named provider at the required EVR installed successfully.
- A rich alternative whose exact-name candidate was too old resolved through
  a versioned virtual provider at epoch 2; RPM/DNF5 accepted
  `2:1.0-1 >= 2:1.0~rc1-1`.
- The inverse tilde case rejected `2:1.0~rc1-1` for a requirement of
  `>= 2:1.0-1`.
- A modified `repomd.xml` with the original detached signature was rejected.
- The translator rejected applicable Debian `Replaces` rather than emitting
  RPM `Obsoletes`; in the separate safe-package transaction, the legacy RPM
  remained installed and the candidate RPM had no `Obsoletes` header.

This is native glibc RPM/DNF5 solver evidence only. It does not qualify
Termux/Bionic RPM behavior, the project stack's RPM/libdnf build, source
catalog conversion, or a physical Android installation. The Fedora 45
container is an ephemeral hosted fixture environment, not a deployment target.
