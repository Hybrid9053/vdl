"""
v2.7.0 audit M1 + M2: finding downloads that are not in the Library.
M1 - never claim "all found" when files or folders could not be read, and
     don't mark the job done then.
M2 - files removed from the Library on purpose (since 2.7.0) are never
     offered again; the import stays repeat-safe. Offline.
"""

import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_legacy  # noqa: E402
import vdl_store as st  # noqa: E402

ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "VDL")
        os.makedirs(self.dir)

    def tearDown(self):
        for folder, dirs, files in os.walk(self.tmp.name):
            for n in dirs + files:
                try:
                    os.chmod(os.path.join(folder, n), 0o755)
                except OSError:
                    pass
        self.tmp.cleanup()

    def put(self, name, folder=None):
        path = os.path.join(folder or self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"x" * 100)
        return path


class Access(Base):
    def test_unreadable_files_are_reported_not_hidden(self):
        if ROOT:
            self.skipTest("root can read everything")
        self.put("Mine [a1].mp4")
        theirs = self.put("Earlier install [b2].mp4")
        os.chmod(theirs, 0)
        result = vdl_legacy.scan([self.dir])
        self.assertEqual([os.path.basename(e["path"]) for e in result.found], ["Mine [a1].mp4"])
        self.assertEqual(result.unreadable, [theirs])
        self.assertFalse(result.complete)

    def test_unreadable_folder_is_reported(self):
        if ROOT:
            self.skipTest("root can read everything")
        locked = os.path.join(self.tmp.name, "Locked")
        self.put("a.mp4", locked)
        os.chmod(locked, 0)
        result = vdl_legacy.scan([self.dir, locked])
        self.assertEqual(result.failed, [locked])
        self.assertFalse(result.complete)

    def test_several_folders_missing_ones_skipped_no_duplicates(self):
        other = os.path.join(self.tmp.name, "Download", "VDL")
        self.put("One [a].mp4")
        self.put("Two [b].mp4", other)
        result = vdl_legacy.scan([self.dir, other, self.dir, os.path.join(self.tmp.name, "nope")])
        self.assertEqual(sorted(os.path.basename(e["path"]) for e in result.found), ["One [a].mp4", "Two [b].mp4"])
        self.assertTrue(result.complete)


class Outcome(unittest.TestCase):
    """The decision after a scan (main.py only shows what this says)."""

    def result(self, found=(), unreadable=(), failed=()):
        r = vdl_legacy.Scan()
        r.found, r.unreadable, r.failed = list(found), list(unreadable), list(failed)
        return r

    def test_never_all_found_when_something_could_not_be_read(self):
        for r, foreign in ((self.result(unreadable=["/d/x.mp4"]), None),
                           (self.result(failed=["/d"]), None),
                           (self.result(), "/sdcard/Download/VDL")):       # folder of an earlier install
            action, state = vdl_legacy.outcome(r, "", asked=True, foreign=foreign)
            self.assertEqual(action, "explain")
            self.assertEqual(state, "no-access")                          # not "done"
            action, state = vdl_legacy.outcome(r, "no-access", asked=False, foreign=foreign)
            self.assertEqual((action, state), (None, "no-access"))        # explained once on its own

    def test_scan_failure_is_not_done(self):
        self.assertEqual(vdl_legacy.outcome(None, "", asked=False), (None, ""))
        self.assertEqual(vdl_legacy.outcome(None, "", asked=True), ("retry-later", ""))

    def test_complete_and_empty_is_done(self):
        self.assertEqual(vdl_legacy.outcome(self.result(), "", asked=True), ("all-found", "done"))
        self.assertEqual(vdl_legacy.outcome(self.result(), "no-access", asked=False), (None, "done"))
        self.assertEqual(vdl_legacy.outcome(self.result(), "declined", asked=True), ("all-found", "declined"))

    def test_found_is_offered_even_if_some_are_unreadable(self):
        r = self.result(found=[{"path": "/d/a.mp4"}], unreadable=["/d/b.mp4"])
        self.assertEqual(vdl_legacy.outcome(r, "", asked=False), ("offer", ""))


class RemovedOnPurpose(Base):
    def setUp(self):
        super().setUp()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))

    def tearDown(self):
        self.store.close()
        super().tearDown()

    def test_removed_download_is_never_offered_again(self):
        kept, removed = self.put("Kept [k].mp4"), self.put("Removed [r].mp4")
        a = self.store.create_item("https://y/k", state=st.DONE, title="Kept", file_path=kept)
        b = self.store.create_item("https://y/r", state=st.DONE, title="Removed", file_path=removed)
        self.store.remove_from_library(b)
        self.assertIsNone(self.store.get(b))
        self.assertTrue(os.path.exists(removed))                          # the file is not touched
        self.assertEqual(self.store.removed_paths(), {os.path.abspath(removed)})
        result = vdl_legacy.scan([self.dir], self.store.known_paths(), self.store.removed_paths())
        self.assertEqual(result.found, [])
        self.assertTrue(result.complete)
        # even a hand-made import list skips it (repeat-safe)
        self.assertEqual(self.store.import_legacy([{"path": removed, "title": "Removed"}]), 0)
        self.assertIsNotNone(self.store.get(a))

    def test_genuinely_old_downloads_are_still_found(self):
        old = self.put("From 2.5 [o].mp4")
        removed = self.put("Removed [r].mp4")
        b = self.store.create_item("https://y/r", state=st.DONE, title="Removed", file_path=removed)
        self.store.remove_from_library(b)
        found = vdl_legacy.discover(self.dir, self.store.known_paths(),
                                    removed_paths=self.store.removed_paths())
        self.assertEqual([e["path"] for e in found], [os.path.abspath(old)])
        self.assertEqual(self.store.import_legacy(found), 1)
        self.assertEqual(self.store.import_legacy(found), 0)              # twice: nothing new

    def test_removing_without_a_file_records_nothing(self):
        item = self.store.create_item("https://y/x", state=st.FAILED, title="No file")
        self.store.remove_from_library(item)
        self.assertEqual(self.store.removed_paths(), set())


class RcUpgrade(unittest.TestCase):
    """Phones with a 2.7.0 release candidate (schema 2) upgrade to schema 3 keeping everything."""

    def test_schema_2_to_3_keeps_spaces_playback_subtitles(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "vdl.db")
            saved = list(st.MIGRATIONS)
            st.MIGRATIONS[:] = saved[:2]
            st.SCHEMA_VERSION = 2
            try:
                s = st.Store(path)
                item = s.create_item("https://y/1", state=st.DONE, title="A", file_path="/d/a.mp4")
                space = s.create_space("Kids")
                s.add_to_space(item, space)
                s.save_playback(item, 90000, 600000, subtitle="sw")
                s.add_subtitle(item, "/d/a.sw.srt", "uploader", "sw", "srt")
                s.close()
            finally:
                st.MIGRATIONS[:] = saved
                st.SCHEMA_VERSION = len(saved)
            s = st.Store(path)
            try:
                self.assertEqual(s.schema_version, st.SCHEMA_VERSION)
                self.assertEqual(s.item_spaces(item), {space})
                self.assertEqual(s.get_playback(item)["position_ms"], 90000)
                self.assertEqual(len(s.item_subtitles(item)), 1)
                self.assertTrue(os.path.exists(path + ".bak-v2"))
            finally:
                s.close()
            conn = sqlite3.connect(path)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            conn.close()


if __name__ == "__main__":
    unittest.main()
