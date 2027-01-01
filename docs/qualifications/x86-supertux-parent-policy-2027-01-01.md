# x86_64 SuperTux and Fortune qualification

## Run and inputs

The corrected workflow passed in CI run `53071474043`, job `164339748667`,
from code commit `23d369c4a78816c26444d9b602ac96d86ffbd356` on
`qualify/x86-supertux-parent-policy-2026-12-31`. The immutable evidence and
signed package bundle is artifact `18374193187`, wrapper SHA-256
`aa5cfd50d54a8c8a4f4152f5b7cff02990724fbb8204feee64eeba5100fee94d`,
747,491,978 bytes.

The earlier failure at run `53068515223` was an incorrect expected digest for
the output of the pinned `debpython/files.py` patch. The upstream helper hash
remains `5221d5ab1fa1b3657ae0881a9818e0e0eea6dd20c44fbb460fa8a2e2a6728d0c`;
applying the checked-in patch produced
`9807c75cc27da002f1104f0883577c3ff30459b1b46c8dd9aa50046da0a5d7c8`, now the
workflow's expected result. The correction did not weaken or skip the
runtime transaction.

The actual runtime was the pinned native x86_64 Termux Runtime PRoot backend,
with `--isolated=net`, using bootstrap artifact `18108929644` (wrapper SHA-256
`1a0b2b46f1938c00cabd8b9c583a110a9a0fecf107b0f9a39f67c69366889312`), inner
bootstrap SHA-256
`d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e`, and
RPM database SHA-256
`5252f1c95cc79e50615685cc79250537cb97363a9297b74a05d8e3b866b70dac`.
The RPM 4.18.1-5 qualification package was test-signed; its exact RPM SHA-256
is `befd8d7e0cede1bc1c9e1c23874ef5202f3206a1d619c0a00c9347b9c614360c` and
the ephemeral signer fingerprint is `87A641942BEDE325065B790D005D68D178FE4A2F`.

## Observed transaction results

- DNF5 reported `dnf5 version 5.4.2.1`.
- The signed SuperTux dependency closure installed `supertux` and
  `supertux-data`; the executable reported `supertux2 v0.7.0.1`.
- Default `--print-datadir` and a separate `--userdir` invocation both
  resolved to the installed data directory. `File::MimeInfo` loaded as `0.37`
  from the test bundle without an install-time CPAN fetch.
- RPM verification reported only the expected rootless PRoot owner/group
  projection (`root:root` RPM headers map to app UID/GID `10001:10001`); file
  content, type, mode, capability, and other verification fields matched.
- SuperTux-first and Fortune-first orders each completed DNF history undo and
  restored the normalized RPM NEVRA inventory. The Fortune-first test seeded
  an existing `share/games` directory and sentinel; both were unchanged after
  undo. The SuperTux-first test began with that path absent and left an empty,
  unowned `0755` parent directory after undo. The gate reports that residue as
  a limitation; this is not byte-for-byte filesystem rollback.
- The strict scanner checked 14 DNF transaction logs and found no failed
  scriptlet or missing command.

This is an isolated PRoot qualification, not a physical Android or
SELinux-enforcing MicroVM test. No graphical Termux:X11 launch or production
publication was performed. The artifact is a private-safe test qualification,
not a production-signed release.
