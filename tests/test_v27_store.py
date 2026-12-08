"""v2.7.0 database: migration 1 -> 2, Spaces, playback positions, subtitles, legacy import. Offline."""

import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store as st  # noqa: E402


def make_v1_database(path):
    """A database exactly as v2.6.0 wrote it (schema 1), with history in it."""
    saved = list(st.MIGRATIONS)
    st.MIGRATIONS[:] = saved[:1]
    st.SCHEMA_VERSION = 1
    try:
        store = st.Store(path)
        a = store.create_item("https://y/1", state=st.DONE, title="Old video", file_path="/x/old.mp4",
                              category="Video")
        b = store.create_item("https://y/2", state=st.PAUSED, title="Half done", bytes_done=10)
        c = store.create_item("https://y/3", state=st.PENDING, title="Collected")
        store.set_setting("player", "vdl")
        store.close()
    finally:
        st.MIGRATIONS[:] = saved
        st.SCHEMA_VERSION = len(saved)
    return a, b, c


class Migration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vdl.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_v26_history_survives_the_upgrade(self):
        a, b, c = make_v1_database(self.path)
        store = st.Store(self.path)
        try:
            self.assertEqual(store.schema_version, st.SCHEMA_VERSION)
            self.assertEqual((store.get(a)["title"], store.get(a)["state"]), ("Old video", st.DONE))
            self.assertEqual((store.get(b)["state"], store.get(b)["bytes_done"]), (st.PAUSED, 10))
            self.assertEqual(store.get(c)["state"], st.PENDING)
            self.assertEqual(store.get_setting("player"), "vdl")
            self.assertEqual([e["to_state"] for e in store.events(a)], [st.DONE])
            self.assertIsNone(store.get(a)["library_thumb"])
            self.assertTrue(os.path.exists(self.path + ".bak-v1"))       # copy kept
            self.assertEqual([s["name"] for s in store.spaces()], list(st.DEFAULT_SPACES))
        finally:
            store.close()

    def test_interrupted_upgrade_rolls_back_and_runs_again(self):
        make_v1_database(self.path)
        real = st._migration_2

        def dies_halfway(conn):                 # starts like the real one, then fails
            conn.execute("BEGIN")
            conn.execute("CREATE TABLE spaces (id INTEGER)")
            raise OSError("power cut")
        st.MIGRATIONS[1] = dies_halfway
        try:
            with self.assertRaises(st.HistoryUnavailable) as cm:     # (audit H1: a clear reason,
                st.Store(self.path)                                 #  the file left alone)
            self.assertIsInstance(cm.exception.__cause__, OSError)
        finally:
            st.MIGRATIONS[1] = real
        conn = sqlite3.connect(self.path)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("spaces", tables)                                 # nothing half-made
        conn.close()
        store = st.Store(self.path)                                        # next start: upgrades
        self.assertEqual(store.schema_version, st.SCHEMA_VERSION)
        self.assertEqual(store.count(), 3)
        store.close()

    def test_fresh_install_gets_the_latest_schema(self):
        store = st.Store(self.path)
        self.assertEqual(store.schema_version, st.SCHEMA_VERSION)
        self.assertEqual(len(store.spaces()), 4)
        store.close()


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def done(self, title, category="Video", **kw):
        return self.store.create_item(f"https://y/{title}", state=st.DONE, title=title,
                                      category=category, file_path=f"/d/{title}.mp4", **kw)


class Spaces(StoreCase):
    def space(self, name):
        return [s for s in self.store.spaces() if s["name"] == name][0]["id"]

    def test_create_rename_delete(self):
        uni = self.store.create_space("  University  ")
        self.assertIn("University", [s["name"] for s in self.store.spaces()])
        self.store.rename_space(uni, "Uni")
        self.assertIn("Uni", [s["name"] for s in self.store.spaces()])
        self.store.delete_space(uni)
        self.assertNotIn("Uni", [s["name"] for s in self.store.spaces()])

    def test_names_are_unique_ignoring_case_and_never_empty(self):
        self.store.create_space("Music")
        with self.assertRaises(st.StoreError):
            self.store.create_space("music")
        with self.assertRaises(st.StoreError):
            self.store.create_space("   ")
        with self.assertRaises(st.StoreError):
            self.store.rename_space(self.space("Music"), "work")

    def test_deleting_a_space_keeps_the_downloads(self):
        item = self.done("Lecture")
        work = self.space("Work")
        self.store.add_to_space(item, work)
        self.store.delete_space(work)
        self.assertEqual(self.store.get(item)["state"], st.DONE)
        self.assertEqual([i["title"] for i in self.store.library()], ["Lecture"])
        self.assertEqual(self.store.item_spaces(item), set())

    def test_membership_several_spaces_move_and_filter(self):
        lecture, song = self.done("Lecture"), self.done("Song", category="Audio")
        learning, work, personal = self.space("Learning"), self.space("Work"), self.space("Personal")
        self.store.add_to_space(lecture, learning)
        self.store.add_to_space(lecture, work)
        self.store.add_to_space(lecture, work)                    # twice: no duplicate
        self.store.add_to_space(song, personal)
        self.assertEqual(self.store.item_spaces(lecture), {learning, work})
        counts = {s["name"]: s["count"] for s in self.store.spaces()}
        self.assertEqual((counts["Learning"], counts["Work"], counts["Personal"]), (1, 1, 1))
        self.assertEqual([i["title"] for i in self.store.library(space_id=learning)], ["Lecture"])
        self.assertEqual(self.store.library_counts(space_id=personal)["Audio"], 1)
        self.store.move_to_space(lecture, work, personal)
        self.assertEqual(self.store.item_spaces(lecture), {learning, personal})
        self.store.remove_from_space(lecture, learning)
        self.assertEqual(self.store.item_spaces(lecture), {personal})
        self.assertEqual(self.store.get(lecture)["state"], st.DONE)  # file/item untouched

    def test_search_inside_a_space(self):
        a, b = self.done("Linear algebra"), self.done("Linear regression")
        learning = self.space("Learning")
        self.store.add_to_space(a, learning)
        self.assertEqual([i["title"] for i in self.store.library(query="linear", space_id=learning)],
                         ["Linear algebra"])

    def test_removing_an_item_removes_its_memberships(self):
        item = self.done("X")
        self.store.add_to_space(item, self.space("Work"))
        self.store.delete(item)
        self.assertEqual({s["name"]: s["count"] for s in self.store.spaces()}["Work"], 0)


class Playback(StoreCase):
    def test_position_saved_and_continue_watching(self):
        a, b = self.done("A"), self.done("B")
        self.store.save_playback(a, 120_000, 600_000)
        time.sleep(0.01)
        self.store.save_playback(b, 30_000, 600_000)
        self.assertEqual([i["title"] for i in self.store.continue_watching()], ["B", "A"])
        self.assertEqual(self.store.get_playback(a)["position_ms"], 120_000)
        row = [i for i in self.store.library() if i["title"] == "A"][0]
        self.assertEqual((row["position_ms"], row["duration_ms"], row["finished"]), (120_000, 600_000, 0))

    def test_finished_videos_leave_continue_watching(self):
        a = self.done("A")
        result = self.store.save_playback(a, 595_000, 600_000)          # last 10 s
        self.assertEqual(result, {"position_ms": 0, "finished": True})
        self.assertEqual(self.store.continue_watching(), [])
        self.store.save_playback(a, 580_000, 600_000)                   # 96.7 %
        self.assertTrue(self.store.get_playback(a)["finished"])

    def test_barely_started_is_not_resumed(self):
        a = self.done("A")
        self.store.save_playback(a, 3_000, 600_000)
        self.assertEqual(self.store.get_playback(a)["position_ms"], 0)
        self.assertEqual(self.store.continue_watching(), [])

    def test_restart_and_unknown_duration(self):
        a = self.done("A")
        self.store.save_playback(a, 60_000, None)
        self.assertEqual(self.store.get_playback(a)["duration_ms"], None)
        self.store.restart_playback(a)
        self.assertEqual(self.store.get_playback(a)["position_ms"], 0)

    def test_choices_are_remembered_and_missing_items_ignored(self):
        a = self.done("A")
        self.store.save_playback(a, 60_000, 600_000, subtitle="sw:file")
        self.store.save_playback(a, 70_000, 600_000)                    # no new choice: kept
        self.assertEqual(self.store.get_playback(a)["subtitle"], "sw:file")
        self.assertIsNone(self.store.save_playback(9999, 1, 2))

    def test_deleted_files_are_not_offered(self):
        a = self.done("A")
        self.store.save_playback(a, 60_000, 600_000)
        self.store.transition(a, st.MISSING)
        self.assertEqual(self.store.continue_watching(), [])


class Subtitles(StoreCase):
    def test_add_list_flag_remove(self):
        a = self.done("A")
        self.assertFalse(self.store.library()[0]["has_subtitles"])
        sid = self.store.add_subtitle(a, "/d/A.en.vtt", "uploader", "en", "vtt")
        self.store.add_subtitle(a, "/d/A.en.vtt", "uploader", "en", "vtt")   # same file: one row
        self.store.add_subtitle(a, "/d/A.en.auto.vtt", "auto", "en", "vtt")
        self.assertEqual([s["kind"] for s in self.store.item_subtitles(a)], ["uploader", "auto"])
        self.assertTrue(self.store.library()[0]["has_subtitles"])
        self.store.remove_subtitle(sid)
        self.assertEqual(len(self.store.item_subtitles(a)), 1)
        with self.assertRaises(st.StoreError):
            self.store.add_subtitle(a, "/d/x.srt", "guessed")


class LegacyImport(StoreCase):
    def test_import_is_repeat_safe_and_skips_known_files(self):
        known = self.done("Known")
        entries = [{"path": "/d/Known.mp4", "title": "Known again"},
                   {"path": "/d/Old one.mp4", "title": "Old one", "size": 5, "mtime": 100.0,
                    "category": "Video", "kind": "video", "source_key": "Youtube:abc", "site": "YouTube"}]
        self.assertEqual(self.store.import_legacy(entries), 1)
        self.assertEqual(self.store.import_legacy(entries), 0)          # second run adds nothing
        titles = sorted(i["title"] for i in self.store.library())
        self.assertEqual(titles, ["Known", "Old one"])
        old = [i for i in self.store.library() if i["title"] == "Old one"][0]
        self.assertEqual((old["state"], old["source_key"], old["meta"]["imported"], old["finished_at"]),
                         (st.DONE, "Youtube:abc", True, 100.0))
        self.assertIsNotNone(known)


if __name__ == "__main__":
    unittest.main()
