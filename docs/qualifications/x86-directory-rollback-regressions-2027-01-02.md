# x86 shared-directory rollback regression matrix

This is a strict, read-only regression expansion for the `share/games` lifecycle boundary. It does not add post-undo cleanup. The earlier native PRoot result remains the observed outcome: when the parent was absent and packages omitted the conflicting shared `%dir`, DNF history undo restored RPM NEVRAs and removed package payloads but left an empty unowned `share/games` directory. The strict snapshot checker must continue to fail that before/after difference.

## Safety decision

The current conversion and DNF history model has no durable transaction provenance for an implicit parent directory. An absent-before/empty-after observation alone does not prove which actor created it. An unconditional `rmdir` after history undo could remove an empty directory created by another package or process. A sound automatic cleanup would need a source-bound create-intent record, a shared owner registry for all packages using the path, and a final no-follow check that the same directory remains empty and unowned. Those pieces are not part of the current transaction contract and are not implemented here. The checker stays read-only: it compares snapshots and flags differences; it never deletes or changes filesystem state.

## Local regression cases

The snapshot tests now cover:

- an initially absent parent versus an initially present empty directory;
- a foreign sentinel and its content hash;
- two package payload owners, preservation of the remaining owner after the first erase, and failure on the final empty-parent residue;
- a failed install that leaves the baseline unchanged versus partial parent creation;
- symlink and non-directory preservation/replacement;
- an intermediate path component that changes when every ancestor is included in the snapshot; and
- read-only comparison with no snapshot mutation.

These are unit/fault-model cases for the checker, not new native RPM transactions. The previous native fixture already qualified both package install orders and recorded the implicit-parent residue; no Bionic runtime is available in this turn, so no new guest transaction was run.

## Local result

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_directory_lifecycle_snapshot -v
```

Observed output:

```text
Ran 13 tests in 0.043s
OK
```

The strict snapshot checker still reports the observed absent-to-empty-directory transition as a failure. There is no claim of full filesystem rollback, and no cleanup is performed to manufacture a pass.
