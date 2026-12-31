# x86 shared parent directory lifecycle

This qualification follows the exact `share/games` source conflict pinned in
`config/termux-x86-supertux-shared-directory-policy.json`. The signed source
DEBs claim different modes (Fortune `0700`, SuperTux data `0755`) for
`/data/data/com.termux/files/usr/share/games`; neither package can safely own
that directory with the current RPM conversion contract.

## Native RPM behavior observed

CI run `53045008400`, head `bcbc61867d5db62ef67847510765f19162d5ccdf`, used
two signed RPM fixtures declaring the same `%dir` and a third fixture with a
conflicting file. Artifact `18362967339` has SHA-256
`afbdf9b6c2322af691abcc856ae5ce3c03fe825f0847c3846bfca532a19fda6d`.

- With two RPM owners, either install order kept the directory after erasing
  the first package and removed it after erasing the last package.
- An initially empty `0711 10001:10001` directory became absent after the last
  owner was erased. A foreign sentinel kept a directory present, but RPM
  changed its mode from `0711` to `0755`.
- A package payload installed through an existing `share/games` symlink and
  wrote into its target. The target and package were changed despite the
  symlink being pre-existing.
- RPM rejected the deliberately conflicting file package before installing
  it. This did not prevent the directory metadata and symlink behaviors above.

These results reject the shared `%dir` owner approach. They also show why the
existing source-scoped omission must protect path traversal explicitly.

## Candidate policy in this branch

For converted packages that contain payload below a pinned conflict path, the
converter still omits only that shared directory entry from RPM file ownership.
It now emits a native Bionic `%pre` check that rejects a symlink or a
non-directory at every component below Termux PREFIX through the policy path.
It requires the bootstrap `termux-bionic-system` capability for that scriptlet.
The check does not create, chmod, chown, or remove the shared parent. Its source
is the path already included in the signed conversion policy identity, and the
converter implementation hash changes the cache identity automatically.

With the directory unowned, RPM preserves an existing empty directory's mode
and leaves foreign contents untouched. If package payload creates a previously
absent parent, RPM leaves that empty implicit parent after package erase. The
candidate explicitly treats that residue as a lifecycle limitation; a clean
RPM inventory rollback is not a claim of full filesystem restoration.

The updated signed fixture uses the same pre-install guard and omits `%dir`.
Run `53046386372`, job `164257955604`, passed against pinned x86 Bionic PRoot
and the qualified bootstrap. It verified both A/B install orders, both payload
owners, an empty unowned parent after last erase, preservation of an existing
empty directory and a foreign sentinel, rejection of the conflicting payload,
and a `%pre` refusal before payload reached a pre-existing symlink target. Its
artifact `18363442691` has SHA-256
`636c57149731109bc9336ca21822aea6b5bed0ada3b0a32bb1c629b8ff91dc2c`.

The hosted evidence validates the fixture contract, not the real SuperTux
packages. The full isolated SuperTux/Fortune run `53046011700` is still in its
runtime step; its result is required before the converted source packages can
be qualified. Release use remains blocked until that run checks both real
package orders against preserved pre-existing files and directory metadata.

## Local checks

Before hosted qualification, the converter policy suite passed 19 tests,
including selected-path-only guard generation, dangling payload symlink
coverage, and native `%pre` rendering. Python compilation, workflow YAML parse,
and `git diff --check` also passed.
