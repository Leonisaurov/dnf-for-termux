# DNF x86_64 release candidate evidence

## Candidate identity

This candidate is branch `qualify/x86-release-candidate-2026-12-31`, based on
the exact tested code head `1c17a66c0d70405b443c39384370e0765cc3ba5b` from
`qualify/x86-coinstall-persist-2026-12-29`. That code includes the x86_64 RPM
4.18.1-5 recipe/qualification and the architecture-independent rich RPM
dependency serializer (`9f2794a`). This candidate does not publish a release
or use production signing material.

## RPM 4.18.1-5 gate

CI run `52901349122`, job `163776629737`, passed on the exact code head above.
The x86_64 Termux package build produced a local qualification DEB
(`d1cbd8a2db488ec3ef5444440a86b00c828cfe45ceb89ed904ddc988898abc44`) and a
test-signed RPM (`befd8d7e0cede1bc1c9e1c23874ef5202f3206a1d619c0a00c9347b9c614360c`).
The ephemeral RPM signer fingerprint was
`87A641942BEDE325065B790D005D68D178FE4A2F`; `rpm -K` reported
`digests signatures OK`.

The pinned native x86_64 Bionic PRoot test resolved the exact
`rpm-4.18.1-5.x86_64` replacement, printed a single-package upgrade plan,
installed it, and loaded the packaged scriptlet PATH macro. A signed fixture
exercised `%post` and `%triggerin`; DNF history undo and `rpm --verifydb` passed.
The RPM artifact was `18303569255` (wrapper SHA-256
`7dda8d991f54e0e843817b37b4a7cc14970c3cb3a6dd777e2032c196ca887a0a`).

## Rich dependency metadata

The candidate retains the change that serializes a complete parenthesized RPM
rich dependency expression as one XML-escaped RPM-MD `name`, instead of
truncating it at the first space. Five focused tests passed for rich `or`,
nested `and`/`if`, XML escaping, and ordinary versioned dependencies. The
runtime SuperTux provider scenario is separately recorded in the earlier
catalog qualification report; this candidate does not claim a new SuperTux
transaction.

## Preserved 717-package x86 stage

The preserved archive corresponding to Actions artifact `18273539295` from
run `52830581581` is the 717-RPM x86_64 stage. Its wrapper SHA-256 is
`c21fcad15330866e17c6624d6c1d5675d556f1006796253bff66d6ac980414d5`.
The archived detached source-manifest signature verified against the included
test public key fingerprint `D1CCFC8F15ECB7341B3106004E56351CC55DEA67`; all
771 entries in its `SHA256SUMS` file matched, including 717 RPMs. All 10
archived `repomd.xml` detached signatures verified with that same key.
This confirms integrity and the stage's qualification signer, not a production
trust key.

The archive's RPM bytes were preserved unchanged. Its repodata was not
regenerated on this candidate branch; the corrected serializer is covered by
focused tests, but a new metadata build and signed-repository consumer run
against this exact 717-package stage remain open. The archive's 717-package
manifest does not include the later isolated SuperTux closure.

## Remaining release gates

- `xdg-utils 1.2.1-2` runs `cpan -Ti File::MimeInfo` during its DEB postinstall.
  The checked signed Termux main/X11 indexes had no offline module provider.
  Its scriptlet is not qualified as successful in a network-isolated DNF
  transaction; no network access or CPAN invocation was added here.
- The exact 717-package stage needs repodata regeneration using this serializer,
  with its output and detached signature verified by the DNF consumer.
- This candidate has not qualified the whole x86 catalog for install,
  execution, undo, or filesystem restoration. No physical Android or
  SELinux-enforcing MicroVM claim is made.
