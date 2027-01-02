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
- Conflicts and Breaks are still rendered as RPM Conflicts. This is a
  conservative/coarser mapping and is not claimed to reproduce every dpkg
  unpack/configure lifecycle nuance.
- Debian Replaces is no longer emitted as RPM Obsoletes. `Replaces` can grant
  file takeover without removing the named package, while RPM Obsoletes can
  schedule package removal. The translator now rejects Replaces until an
  explicit safe policy exists.

## Verification

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_deb_rpm_versioned_provides -v
```

The fixture suite covers the prior failure, its inverse negative, epoch
comparison, Pre-Depends, emitted versioned relation, rich alternatives,
architecture aliases and qualifiers, explicit Conflicts/Breaks rendering, and
fail-closed Replaces. These are translator tests only; an authenticated source
index, real RPM headers, DNF solver, install, and rollback remain unverified by
this slice.
