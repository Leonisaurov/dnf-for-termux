import importlib.machinery
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = importlib.machinery.SourceFileLoader(
    "implicit_directory_journal", str(ROOT / "scripts/implicit_directory_journal.py")
).load_module()


class ImplicitDirectoryJournalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "root"
        self.root.mkdir()
        (self.root / "share").mkdir()
        self.path = self.base / "journal.json"
        self.key = b"unit-test-key-material-32-bytes!!"
        self.journal = JOURNAL.ImplicitDirectoryJournal(
            self.root, self.path, self.key, trusted_single_writer_fixture=True
        )
        self.journal.initialize()

    def tearDown(self):
        self.journal.close()
        self.temporary.cleanup()

    def committed_creation(self, relative="share/games"):
        self.journal.start_transaction("install-a", "pkg-a")
        self.journal.create_for_test_transaction("install-a", "pkg-a", relative)
        self.journal.finish_transaction("install-a", True)
        return relative

    def release(self, relative="share/games", tx="erase-a", package="pkg-a"):
        self.journal.start_transaction(tx, package)
        self.journal.release_owner_after_test_erase(relative, tx, package)
        self.journal.finish_transaction(tx, True)

    def test_callback_created_empty_dir_is_only_planned_not_removed(self):
        rel = self.committed_creation()
        self.release(rel)
        before = self.journal._identity(rel)
        self.assertEqual(self.journal.plan_cleanup(rel, []),
                         (False, "cleanup eligibility is limited to an explicitly trusted test fixture"))
        self.assertEqual(self.journal.plan_cleanup(rel, [], test_only=True),
                         (True, "eligible for a separately reviewed cleanup operation"))
        self.assertEqual(self.journal.plan_cleanup(rel, [], test_only=True),
                         (True, "eligible for a separately reviewed cleanup operation"))
        self.assertEqual(self.journal._identity(rel), before)
        self.assertTrue((self.root / rel).is_dir())  # no deletion API exists

    def test_preexisting_empty_directory_never_gets_provenance(self):
        (self.root / "share/games").mkdir()
        self.journal.start_transaction("install-a", "pkg-a")
        with self.assertRaises(JOURNAL.JournalError):
            self.journal.begin_directory_intent("install-a", "pkg-a", "share/games")
        self.assertNotIn(b"share/games", self.path.read_bytes())

    def test_foreign_sentinel_blocks_planning(self):
        rel = self.committed_creation()
        self.release(rel)
        (self.root / rel / "foreign").write_text("keep")
        self.assertEqual(self.journal.plan_cleanup(rel, [])[0], False)
        self.assertEqual((self.root / rel / "foreign").read_text(), "keep")

    def test_other_package_owner_blocks_until_released(self):
        rel = self.committed_creation()
        self.journal.start_transaction("install-b", "pkg-b")
        self.journal.add_shared_owner(rel, "install-b", "pkg-b")
        self.journal.finish_transaction("install-b", True)
        self.release(rel)
        self.assertIn("owner remains", self.journal.plan_cleanup(rel, [])[1])
        self.journal.start_transaction("erase-b", "pkg-b")
        self.journal.release_owner_after_test_erase(rel, "erase-b", "pkg-b")
        self.journal.finish_transaction("erase-b", True)
        self.assertTrue(self.journal.plan_cleanup(rel, [], test_only=True)[0])

    def test_failed_owner_release_transaction_blocks(self):
        rel = self.committed_creation()
        # The cleanup planner requires every owner to have been released. A
        # separate failed transaction cannot be used to release the owner.
        self.journal.start_transaction("erase-a", "pkg-a")
        self.journal.release_owner_after_test_erase(rel, "erase-a", "pkg-a")
        self.journal.finish_transaction("erase-a", False)
        self.assertIn("release transaction", self.journal.plan_cleanup(rel, [])[1])

    def test_crash_after_mkdir_before_attestation_remains_ineligible(self):
        self.journal.start_transaction("install-a", "pkg-a")
        real_replace = os.replace
        calls = 0
        def fail_attestation(source, target, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected crash before attestation replace")
            return real_replace(source, target, **kwargs)
        with mock.patch.object(JOURNAL.os, "replace", side_effect=fail_attestation):
            with self.assertRaises(OSError):
                self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.assertTrue((self.root / "share/games").is_dir())
        self.journal.finish_transaction("install-a", False)
        allowed, reason = self.journal.plan_cleanup("share/games", [])
        self.assertFalse(allowed)
        self.assertIn("callback", reason)

    def test_swap_after_atomic_publication_is_not_attested_as_creation(self):
        self.journal.start_transaction("install-a", "pkg-a")
        real_rename = self.journal._rename_noreplace
        def publish_then_swap(source_parent, source, target_parent, target):
            real_rename(source_parent, source, target_parent, target)
            (self.root / "share/games").rename(self.root / "share/original")
            (self.root / "share/games").mkdir()
        with mock.patch.object(self.journal, "_rename_noreplace", side_effect=publish_then_swap):
            with self.assertRaises(JOURNAL.JournalError):
                self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.journal.finish_transaction("install-a", False)
        self.assertFalse(self.journal.plan_cleanup("share/games", [])[0])

    def test_no_replace_publication_rejects_concurrent_destination_creation(self):
        self.journal.start_transaction("install-a", "pkg-a")
        real_rename = self.journal._rename_noreplace
        def create_target_then_publish(source_parent, source, target_parent, target):
            (self.root / "share/games").mkdir()
            return real_rename(source_parent, source, target_parent, target)
        with mock.patch.object(self.journal, "_rename_noreplace", side_effect=create_target_then_publish):
            with self.assertRaises(FileExistsError):
                self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.journal.finish_transaction("install-a", False)
        self.assertFalse(self.journal.plan_cleanup("share/games", [])[0])

    def test_same_uid_stage_swap_is_outside_trust_and_denied_by_default(self):
        root = self.base / "untrusted-root"
        root.mkdir()
        (root / "share").mkdir()
        journal_path = self.base / "untrusted-journal.json"
        untrusted = JOURNAL.ImplicitDirectoryJournal(root, journal_path, self.key)
        try:
            untrusted.initialize()
            untrusted.start_transaction("install-a", "pkg-a")
            real_mkdir = os.mkdir
            stage_inodes = []
            def swap_stage(name, mode=0o777, *, dir_fd=None):
                result = real_mkdir(name, mode, dir_fd=dir_fd)
                if isinstance(name, str) and name.startswith(".dnf-journal-stage-"):
                    original = name + "-original"
                    os.rename(name, original, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                    real_mkdir(name, mode, dir_fd=dir_fd)
                    stage_inodes.append((
                        os.stat(original, dir_fd=dir_fd, follow_symlinks=False).st_ino,
                        os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_ino,
                    ))
                return result
            with mock.patch.object(JOURNAL.os, "mkdir", side_effect=swap_stage):
                untrusted.create_for_test_transaction("install-a", "pkg-a", "share/games")
            self.assertNotEqual(*stage_inodes[0])
            untrusted.finish_transaction("install-a", True)
            untrusted.start_transaction("erase-a", "pkg-a")
            untrusted.release_owner_after_test_erase("share/games", "erase-a", "pkg-a")
            untrusted.finish_transaction("erase-a", True)
            self.assertFalse(untrusted.plan_cleanup("share/games", [], test_only=True)[0])
        finally:
            untrusted.close()

    def test_path_swap_between_open_and_empty_check_is_rejected(self):
        rel = self.committed_creation()
        self.release(rel)
        real_listdir = os.listdir
        def list_then_swap(fd):
            entries = real_listdir(fd)
            (self.root / rel).rename(self.root / "share/original")
            (self.root / rel).mkdir()
            return entries
        with mock.patch.object(JOURNAL.os, "listdir", side_effect=list_then_swap):
            allowed, reason = self.journal.plan_cleanup(rel, [])
        self.assertFalse(allowed)
        self.assertIn("changed", reason)

    def test_journal_lock_symlink_replacement_is_rejected(self):
        lock = self.base / "journal.json.lock"
        moved = self.base / "saved-lock"
        lock.rename(moved)
        lock.symlink_to(moved)
        with self.assertRaises(OSError):
            self.journal.start_transaction("install-a", "pkg-a")

    def test_group_or_other_accessible_journal_parent_is_rejected(self):
        exposed = self.base / "exposed"
        exposed.mkdir(mode=0o700)
        exposed.chmod(0o755)
        with self.assertRaisesRegex(JOURNAL.JournalError, "no group/other permissions"):
            JOURNAL.ImplicitDirectoryJournal(self.root, exposed / "journal.json", self.key)

    def test_root_open_is_pinned_before_path_replacement(self):
        root = self.base / "race-root"
        root.mkdir()
        (root / "share").mkdir()
        journal_path = self.base / "race-journal.json"
        moved = self.base / "race-root-opened"
        real_open = os.open
        swapped = False
        def open_then_swap(path, *args, **kwargs):
            nonlocal swapped
            fd = real_open(path, *args, **kwargs)
            if not swapped and os.fspath(path) == os.fspath(root):
                swapped = True
                root.rename(moved)
                root.mkdir()
                (root / "share").mkdir()
            return fd
        with mock.patch.object(JOURNAL.os, "open", side_effect=open_then_swap):
            pinned = JOURNAL.ImplicitDirectoryJournal(root, journal_path, self.key)
        try:
            pinned.initialize()
            pinned.start_transaction("install-a", "pkg-a")
            pinned.create_for_test_transaction("install-a", "pkg-a", "share/games")
            pinned.finish_transaction("install-a", True)
            self.assertTrue((moved / "share/games").is_dir())
            self.assertFalse((root / "share/games").exists())
        finally:
            pinned.close()

    def test_incomplete_intent_after_crash_is_rejected(self):
        self.journal.start_transaction("install-a", "pkg-a")
        self.journal.begin_directory_intent("install-a", "pkg-a", "share/games")
        # Simulate crash after durable intent, before mkdir/attestation.
        self.assertIn("callback", self.journal.plan_cleanup("share/games", [])[1])
        self.journal.finish_transaction("install-a", False)
        self.assertIn("callback", self.journal.plan_cleanup("share/games", [])[1])

    def test_rpm_style_implicit_mkdir_without_callback_is_never_eligible(self):
        self.journal.start_transaction("install-a", "pkg-a")
        self.journal.begin_directory_intent("install-a", "pkg-a", "share/games")
        # Model RPM creating the path internally without invoking the journal
        # callback. The observation after the fact must not become provenance.
        (self.root / "share/games").mkdir()
        self.journal.finish_transaction("install-a", True)
        self.assertFalse(self.journal.plan_cleanup("share/games", [])[0])

    def test_failed_install_after_callback_is_rejected(self):
        self.journal.start_transaction("install-a", "pkg-a")
        self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.journal.finish_transaction("install-a", False)
        self.journal.start_transaction("erase-a", "pkg-a")
        self.journal.release_owner_after_test_erase("share/games", "erase-a", "pkg-a")
        self.journal.finish_transaction("erase-a", True)
        self.assertIn("did not complete", self.journal.plan_cleanup("share/games", [])[1])

    def test_missing_or_tampered_journal_is_rejected(self):
        rel = self.committed_creation()
        self.release(rel)
        self.path.unlink()
        self.assertIn("missing", self.journal.plan_cleanup(rel, [])[1])
        self.journal.initialize()
        envelope = json.loads(self.path.read_text())
        envelope["payload"]["schema"] = 999
        self.path.write_text(json.dumps(envelope))
        self.assertIn("authentication", self.journal.plan_cleanup(rel, [])[1])

    def test_root_replacement_fails_binding(self):
        rel = self.committed_creation()
        self.release(rel)
        self.journal.close()
        moved = self.base / "old-root"
        os.rename(self.root, moved)
        self.root.mkdir()
        self.journal = JOURNAL.ImplicitDirectoryJournal(self.root, self.path, self.key)
        self.assertIn("root identity", self.journal.plan_cleanup(rel, [])[1])

    def test_path_escape_and_dot_components_rejected(self):
        for rel in ("../outside", "/absolute", "share/../games", "share//games"):
            with self.assertRaises(JOURNAL.JournalError):
                self.journal._safe_relative(rel)

    def test_symlink_parent_and_symlink_target_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.root / "share-link").symlink_to(outside, target_is_directory=True)
        self.journal.start_transaction("install-a", "pkg-a")
        with self.assertRaises(OSError):
            self.journal.begin_directory_intent("install-a", "pkg-a", "share-link/games")
        self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.journal.finish_transaction("install-a", True)
        # Replace the directory entry with a symlink. The planner must lstat it.
        (self.root / "share/games").rename(self.root / "share/games-old")
        (self.root / "share/games").symlink_to(outside, target_is_directory=True)
        self.assertFalse(self.journal.plan_cleanup("share/games", [])[0])

    def test_stale_inode_and_mode_are_rejected(self):
        rel = self.committed_creation()
        self.release(rel)
        old = self.root / rel
        old.rename(self.root / "share/games-old")
        old.mkdir()
        self.assertIn("stale", self.journal.plan_cleanup(rel, [])[1])

    def test_release_refreshes_identity_but_rejects_replaced_directory(self):
        rel = self.committed_creation()
        os.chmod(self.root / rel, 0o700)
        self.release(rel)
        self.assertTrue(self.journal.plan_cleanup(rel, [], test_only=True)[0])

        rel2 = "share/other"
        self.journal.start_transaction("install-b", "pkg-b")
        self.journal.create_for_test_transaction("install-b", "pkg-b", rel2)
        self.journal.finish_transaction("install-b", True)
        (self.root / rel2).rename(self.root / "share/other-old")
        (self.root / rel2).mkdir()
        self.journal.start_transaction("erase-b", "pkg-b")
        with self.assertRaises(JOURNAL.JournalError):
            self.journal.release_owner_after_test_erase(rel2, "erase-b", "pkg-b")

    def test_rpm_ownership_must_be_explicitly_empty(self):
        rel = self.committed_creation()
        self.release(rel)
        self.assertIn("unverified", self.journal.plan_cleanup(rel, None)[1])
        self.assertIn("owner remains", self.journal.plan_cleanup(rel, ["foreign-rpm"])[1])

    def test_concurrent_active_owner_blocks(self):
        rel = self.committed_creation()
        self.release(rel)
        self.journal.start_transaction("another-install", "pkg-b")
        self.journal.add_shared_owner(rel, "another-install", "pkg-b")
        # A pending transaction cannot be silently treated as no owner.
        self.assertIn("active transaction", self.journal.plan_cleanup(rel, [])[1])

    def test_atomic_replace_failure_preserves_old_authenticated_journal(self):
        original = self.path.read_bytes()
        with mock.patch.object(JOURNAL.os, "replace", side_effect=OSError("injected replace failure")):
            with self.assertRaises(OSError):
                self.journal.start_transaction("install-a", "pkg-a")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.base.glob("journal.json.tmp-*")), [])


if __name__ == "__main__":
    unittest.main()
