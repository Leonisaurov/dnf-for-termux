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
        self.journal = JOURNAL.ImplicitDirectoryJournal(self.root, self.path, self.key)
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
                         (True, "eligible for a separately reviewed cleanup operation"))
        self.assertEqual(self.journal.plan_cleanup(rel, []),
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
        self.assertTrue(self.journal.plan_cleanup(rel, [])[0])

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
        def fail_attestation(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected crash before attestation replace")
            return real_replace(source, target)
        with mock.patch.object(JOURNAL.os, "replace", side_effect=fail_attestation):
            with self.assertRaises(OSError):
                self.journal.create_for_test_transaction("install-a", "pkg-a", "share/games")
        self.assertTrue((self.root / "share/games").is_dir())
        self.journal.finish_transaction("install-a", False)
        allowed, reason = self.journal.plan_cleanup("share/games", [])
        self.assertFalse(allowed)
        self.assertIn("callback", reason)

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
