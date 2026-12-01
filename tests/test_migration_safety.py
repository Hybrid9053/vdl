"""
v2.7.0 audit H1: a failed history upgrade must never make a valid history
disappear. Only a really damaged file is set aside; storage full, locks,
missing permission and interrupted upgrades leave the file untouched. Offline.
"""

import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store as st  # noqa: E402


class MigrationSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vdl.db")
        self.saved = list(st.MIGRATIONS)
        # a real v2.6.0 history (schema 1) with records
        st.MIGRATIONS[:] = self.saved[:1]
        st.SCHEMA_VERSION = 1
        s = st.Store(self.path)
        s.create_item("https://y/1", state=st.DONE, title="Kept A", file_path="/d/a.mp4")
        s.create_item("https://y/2", state=st.PAUSED, title="Paused B")
        s.close()
        st.MIGRATIONS[:] = self.saved
        st.SCHEMA_VERSION = len(self.saved)

    def tearDown(self):
        st.MIGRATIONS[:] = self.saved
        st.SCHEMA_VERSION = len(self.saved)
        st.CONNECT_TIMEOUT = 10
        os.chmod(self.tmp.name, 0o755)
        for name in os.listdir(self.tmp.name):
            os.chmod(os.path.join(self.tmp.name, name), 0o644)
        self.tmp.cleanup()

    def state(self, path=None):
        conn = sqlite3.connect(path or self.path)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            titles = sorted(r[0] for r in conn.execute("SELECT title FROM items"))
        finally:
            conn.close()
        return version, "spaces" in tables, titles

    @staticmethod
    def read(path):
        with open(path, "rb") as fh:
            return fh.read()

    def aside_files(self):
        return [n for n in os.listdir(self.tmp.name) if ".corrupt-" in n]

    def failing_migration(self, error):
        def broken(conn):
            conn.execute("BEGIN")
            conn.execute("CREATE TABLE spaces (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("ALTER TABLE items ADD COLUMN library_thumb TEXT")
            raise error
        st.MIGRATIONS[1] = broken

    def assert_untouched_then_upgrades(self):
        self.assertEqual(self.aside_files(), [])                      # never set aside
        self.assertEqual(self.state(), (1, False, ["Kept A", "Paused B"]))   # rolled back, all kept
        self.assertEqual(self.state(self.path + ".bak-v1")[2], ["Kept A", "Paused B"])
        st.MIGRATIONS[:] = self.saved                                  # next start: works
        s = st.Store(self.path)
        try:
            self.assertEqual(s.schema_version, len(self.saved))
            self.assertIsNone(s.reset_reason)
            self.assertEqual(sorted(i["title"] for i in s.library()), ["Kept A"])
        finally:
            s.close()

    def test_storage_full_during_upgrade(self):
        self.failing_migration(sqlite3.OperationalError("database or disk is full"))
        with self.assertRaises(st.HistoryUnavailable) as cm:
            st.Store(self.path)
        self.assertIn("storage is full", str(cm.exception))
        self.assert_untouched_then_upgrades()

    def test_interrupted_upgrade(self):
        self.failing_migration(RuntimeError("power cut"))
        with self.assertRaises(st.HistoryUnavailable):
            st.Store(self.path)
        self.assert_untouched_then_upgrades()

    def test_locked_by_another_connection(self):
        st.CONNECT_TIMEOUT = 0.2
        other = sqlite3.connect(self.path, isolation_level=None)
        other.execute("BEGIN EXCLUSIVE")                 # a real SQLite lock
        try:
            with self.assertRaises(st.HistoryUnavailable) as cm:
                st.Store(self.path)
            self.assertIn("in use", str(cm.exception))
        finally:
            other.execute("ROLLBACK")
            other.close()
        self.assert_untouched_then_upgrades()

    def test_no_permission_to_write(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root ignores file permissions")
        os.chmod(self.path, stat.S_IRUSR)
        os.chmod(self.tmp.name, stat.S_IRUSR | stat.S_IXUSR)     # can't create the backup or journal
        try:
            with self.assertRaises(st.HistoryUnavailable):
                st.Store(self.path, lock=False)
        finally:
            os.chmod(self.tmp.name, 0o755)
            os.chmod(self.path, 0o644)
        self.assertFalse(any(n.endswith(".tmp") for n in os.listdir(self.tmp.name)))
        self.assertEqual(self.aside_files(), [])
        self.assertEqual(self.state()[2], ["Kept A", "Paused B"])

    def test_failed_backup_never_replaces_a_good_one(self):
        good = self.path + ".bak-v1"
        shutil.copy2(self.path, good)
        before = self.read(good)
        with mock.patch.object(st.shutil, "copy2", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(st.HistoryUnavailable) as cm:
                st.Store(self.path)
        self.assertIn("storage is full", str(cm.exception))
        self.assertEqual(self.read(good), before)
        self.assertFalse(os.path.exists(good + ".tmp"))
        self.assertEqual(self.state(), (1, False, ["Kept A", "Paused B"]))

    def test_really_damaged_file_is_still_set_aside(self):
        with open(self.path, "r+b") as fh:                 # damage the pages, keep the header
            fh.seek(4096)
            fh.write(b"\x00garbage" * 2000)
        s = st.Store(self.path)
        try:
            self.assertIsNotNone(s.reset_reason)
            self.assertEqual(s.count(), 0)
        finally:
            s.close()
        self.assertEqual(len([n for n in self.aside_files() if not n.endswith(("-wal", "-shm"))]), 1)

    def test_not_a_database_is_set_aside(self):
        with open(self.path, "wb") as fh:
            fh.write(b"this is not a database" * 100)
        s = st.Store(self.path)
        try:
            self.assertIsNotNone(s.reset_reason)
        finally:
            s.close()
        self.assertTrue(self.aside_files())

    def test_reasons_are_plain(self):
        self.assertIn("storage is full", st._unavailable_reason(sqlite3.OperationalError("database or disk is full")))
        self.assertIn("storage is full", st._unavailable_reason(OSError(28, "No space left on device")))
        self.assertIn("in use", st._unavailable_reason(sqlite3.OperationalError("database is locked")))
        self.assertIn("not allowed", st._unavailable_reason(
            sqlite3.OperationalError("attempt to write a readonly database")))
        self.assertFalse(st._is_corruption(sqlite3.OperationalError("database or disk is full")))
        self.assertTrue(st._is_corruption(sqlite3.DatabaseError("file is not a database")))


if __name__ == "__main__":
    unittest.main()
