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

The first full isolated SuperTux/Fortune run `53046011700`, job
`164256712370`, converted and signed the exact source closure, verified the
repo, provisioned the pinned x86 Bionic PRoot, and entered the real DNF
transaction. It reported `supertux2 v0.7.0.1`, checked 5,450 payload entries
with only the expected rootless PRoot U/G projection, passed the post-install
ownership projection, and recorded `share/games` as `755 10001:10001`. The
transaction log gate did not report failed scriptlets. `dnf5 history undo`
removed the packages and restored normalized RPM inventory. The run stopped
because its old assertion expected the initially absent implicit parent to be
absent after undo; actual observed state was the empty unowned directory at
`755 10001:10001`, with no sentinel. Artifact `18364310135` has SHA-256
`bf06dc7e6f4d9d9763af51cc1ae250578ae2a60fc9698d9cd1878bb00647dec7`.

The workflow asserts that this residual is an empty ordinary directory with
the expected mode and app UID/GID, checks the sentinel is absent, and
continues to the second install order. Run `53048929322`, job `164266266564`,
passed both real package orders. This is explicitly limited filesystem
rollback: payload and RPM inventory return to baseline, while an implicit
parent created by payload installation remains. Full parent lifecycle
qualification is still pending.

## Strict parent rollback gate

The `share/games` packaging canary is not a full-filesystem rollback gate. A
separate checker, `scripts/check-directory-lifecycle-snapshot.py`, compares
before/after JSON snapshots for selected paths. A snapshot records `absent`,
directory mode and owner, regular-file mode/owner/size/content hash, or
symlink owner and target. Any changed path fails with exit status 1. This
detects the currently observed absent-to-empty-directory transition instead
of accepting it as rollback.

The plain shared `%dir` owner approach was tested and rejected by native RPM
fixtures in run `53045008400`: the last owner erase removed an initially empty
directory; a pre-existing directory with a non-default mode was changed to
0755; and RPM followed a pre-existing symlink while installing payload. A
generic stateful owner package has not been qualified. To be acceptable it
must bind its behavior to the exact source/path policy and preserve the
initial absent/present state, directory mode/owner, foreign contents, and
symlink refusal across both install orders and DNF undo. The existing fixtures
show that `%dir` ownership alone does not meet those conditions.

The strict checker intentionally fails on the actual observed state: before
`share/games` is absent; after undo it is an empty 0755 directory owned by
PRoot UID/GID 10001:10001. No code or test deletes that residue to manufacture
a pass. Full parent lifecycle qualification remains pending until a
source-bound package lifecycle policy passes the strict snapshot gate.

Observed checker output for that state:

```text
$ python3 scripts/check-directory-lifecycle-snapshot.py --before before.json --after after.json
FAIL: filesystem state changed: /data/data/com.termux/files/usr/share/games: before={'type': 'absent'}; after={'type': 'directory', 'mode': 493, 'uid': 10001, 'gid': 10001}
exit status: 1
```

The strict checker has local positive/negative fixtures for an unchanged
directory and sentinel, absent-parent residue, changed mode/owner, symlink
replacement, and same-length file-content changes. It is a separate gate and
does not change the status of the package transaction canary above.

## Local checks

Before hosted qualification, the converter policy suite passed 19 tests,
including selected-path-only guard generation, dangling payload symlink
coverage, and native `%pre` rendering. Python compilation, workflow YAML parse,
and `git diff --check` also passed.
