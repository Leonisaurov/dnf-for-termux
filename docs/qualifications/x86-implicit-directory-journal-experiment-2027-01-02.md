# Implicit-directory provenance journal experiment

## Scope and decision

This is an isolated Python prototype on the review branch
`qualify/x86-implicit-directory-journal-2027-01-02`. It only creates files and
directories in `TemporaryDirectory` test roots. Its planner returns an
eligibility decision; there is deliberately no removal method, RPM hook,
scriptlet, runtime integration, or call to `rmdir`.

The experiment demonstrates a narrow test-only creation path: the callback
persists an intent, creates a randomized staging directory in the pinned,
private journal-parent directory, retains its descriptor, and publishes it to
the target parent with Linux `renameat2(RENAME_NOREPLACE)`. The staging and
target parents must be on the same filesystem. The journal stores identity
from the retained descriptor, never from a later lookup of the destination
name. The journal parent must be owned by the current user and grant no group
or other permissions. This is a **single trusted writer fixture** assumption; another
process running under the same UID can still manipulate the staging parent and
has access to the same-user journal/key boundary. HMAC is tamper evidence
against parties without the key, not authentication against the same UID.

Runtime eligibility is denied by default. A positive point-in-time test
decision requires the explicit `trusted_single_writer_fixture=True` constructor
precondition and `test_only=True` planner opt-in. If publication is unavailable,
the destination appears concurrently, or a swap is observed before
attestation, the operation fails closed. A crash after publication but before
the journal commit leaves an intent that is never eligible. The reproduced
same-UID stage swap is explicitly outside the trusted-fixture assumption and
is denied whenever that assumption is not granted. Simulating RPM making the
same directory without calling this callback also remains ineligible. This
still does **not** establish provenance for RPM's current implicit parent
creation.

## Prototype safeguards

- Journal records are canonical JSON with an HMAC-SHA256 checked against a key
  supplied by the caller; the key is not stored in the journal. Writes use a
  same-directory temporary file, `fsync`, atomic replace, and parent-directory
  `fsync`, under an exclusive file lock.
- The test root and journal-parent directories are opened first and pinned by
  descriptors. The journal parent must be owned by the current user and not
  group/other writable. Journal and lock files reject symlinks; the lock must
  be a private regular file. A root-path replacement after opening cannot
  redirect operations to a replacement root.
- The journal binds to the test root device/inode. Paths must be root-relative
  and contain no empty, `.` or `..` components. Traversal opens each parent
  with `O_DIRECTORY | O_NOFOLLOW`; target checks use `lstat` semantics.
- A positive plan requires a callback-attested creation, successful creator
  and owner-release transactions, no recorded package owners, an explicitly
  empty RPM-owner result, the same device/inode/mode/uid/gid/ctime identity,
  and an empty directory. Missing or unauthenticated journal, a concurrent
  owner, symlink, foreign file, stale identity, or unknown RPM ownership fails
  closed.
- The planner opens the directory once, checks identity and emptiness through
  that descriptor, then checks that the destination name still refers to the
  same identity. The default planner result is no-op/deny; a positive result
  requires the explicit `test_only=True` opt-in. It is still only a
  point-in-time test decision: there is no RPM transaction lock or cleanup
  operation, so a positive result is not authority to remove a path later.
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
mkdir and after publication/before attestation); the reported post-publication
destination swap; the reported same-UID staging-name swap under the
untrusted/default-deny mode; concurrent destination creation and no-replace
collision; missing and tampered journals; root open/path swap; lock symlink
replacement; path traversal; parent and target symlinks; stale inode/mode;
unverified or foreign RPM owners; active transactions; and atomic-replace
fault injection. None of these tests models an actual RPM transaction.

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_implicit_directory_journal tests.test_directory_lifecycle_snapshot -v
```

The existing snapshot regression suite is included to guard against changing
the strict observed-filesystem contract while experimenting with the planner.
