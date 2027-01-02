# Implicit-directory provenance journal experiment

## Scope and decision

This is an isolated Python prototype on the review branch
`qualify/x86-implicit-directory-journal-2027-01-02`. It only creates files and
directories in `TemporaryDirectory` test roots. Its planner returns an
eligibility decision; there is deliberately no removal method, RPM hook,
scriptlet, runtime integration, or call to `rmdir`.

The experiment demonstrates that a conservative journal can distinguish a
directory created by its own test callback from an observation made after the
fact. The callback first persists an intent, then performs `mkdir` relative to
no-follow directory descriptors, then persists the observed directory
identity. If an exception or crash occurs between `mkdir` and the second
journal commit, the record remains an intent and is never eligible. Simulating
RPM making the same directory without calling the callback also remains
ineligible. Therefore this prototype does **not** establish provenance for
RPM's current implicit parent creation.

## Prototype safeguards

- Journal records are canonical JSON with an HMAC-SHA256 checked against a key
  supplied by the caller; the key is not stored in the journal. Writes use a
  same-directory temporary file, `fsync`, atomic replace, and parent-directory
  `fsync`, under an exclusive file lock.
- The journal binds to the test root device/inode. Paths must be root-relative
  and contain no empty, `.` or `..` components. Traversal opens each parent
  with `O_DIRECTORY | O_NOFOLLOW`; target checks use `lstat` semantics.
- A positive plan requires a callback-attested creation, successful creator
  and owner-release transactions, no recorded package owners, an explicitly
  empty RPM-owner result, the same device/inode/mode/uid/gid/ctime identity,
  and an empty directory. Missing or unauthenticated journal, a concurrent
  owner, symlink, foreign file, stale identity, or unknown RPM ownership fails
  closed.
- Shared-owner tests ensure the first package release cannot make a path
  eligible while a second owner remains. A failed owner-release transaction is
  rejected even if its tentative journal update removed the owner entry.
- The planner is idempotent and read-only. The existing strict snapshot checker
  remains unchanged and continues to report an initially absent directory
  left behind after undo.

This is a test mechanism, not a production security design. In particular,
HMAC key custody/rotation and a transaction-wide durable owner registry are
not integrated with DNF or RPM. The `release_owner_after_test_erase` method
models an externally confirmed test erase; it does not establish that RPM
reported a complete erase.

## Required integration boundary

The current RPM path can create implicit parent directories while unpacking
files, outside any callback in this prototype. A post-transaction scan cannot
prove which process created an absent-before path. To safely consider cleanup,
RPM integration would need a transaction-layer callback around the actual
`mkdirat` operation that atomically records an exclusive create intent and the
resulting no-follow inode identity, plus durable all-package owner accounting
and a successful transaction completion record. Without that integration,
RPM-created implicit directories must remain ineligible. No post-undo cleanup
should be added based solely on an empty-directory scan.

## Regression coverage

The temporary-root suite covers successful callback creation and read-only,
repeatable planning; pre-existing empty directories; foreign sentinels;
shared owners; failed and incomplete transactions; both crash windows (before
mkdir and after mkdir/before attestation); missing and tampered journals; root
replacement; path traversal; parent and target symlinks; stale inode/mode;
unverified or foreign RPM owners; active transactions; and atomic-replace
fault injection. None of these tests models an actual RPM transaction.

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_implicit_directory_journal tests.test_directory_lifecycle_snapshot -v
```

The existing snapshot regression suite is included to guard against changing
the strict observed-filesystem contract while experimenting with the planner.
