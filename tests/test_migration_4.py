"""
v3.0 Phase 2: migration 4 (schema 3 -> 4) adds the Plan table, plan_items,
and nothing else. No Kivy.

* every row of every schema-3 table is unchanged, and vdl.db.bak-v3 is the
  history exactly as it was;
* the part-watched downloads (today's Continue Watching) are put into the
  Plan, so they stay in Continue - also one whose file is missing at the
  time (an SD card not mounted): it shows again when the file is back;
  nothing else is;
* a failure halfway rolls back to schema 3 with nothing half-made, and the
  next start upgrades again;
* code that knows only schema 3 refuses the upgraded history ("newer") and
  leaves it alone;
* the foreign key removes a Plan entry with its download.
"""

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import v28_fixture  # noqa: E402
import vdl_store as st  # noqa: E402


def schema3_store(path):
    """A Store that stops at schema 3 (what 2.9.0 / Phase 1 wrote)."""
    saved = list(st.MIGRATIONS)
    st.MIGRATIONS[:] = saved[:3]
    st.SCHEMA_VERSION = 3
    try:
        return st.Store(path)
    finally:
        st.MIGRATIONS[:] = saved
        st.SCHEMA_VERSION = len(saved)


def plan_rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT item_id, added_at, started_at, done_at FROM plan_items ORDER BY item_id").fetchall()
    finally:
        conn.close()


class Migration4(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "data", "vdl.db")
        self.media = os.path.join(self.tmp, "media")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_schema3(self):
        """A schema-3 history with every case the seed must tell apart."""
        s = schema3_store(self.db)
        os.makedirs(self.media, exist_ok=True)
        ids = {}
        for name in ("partial", "finished", "short", "never", "missing_partial", "other_partial"):
            path = os.path.join(self.media, name + ".mp4")
            with open(path, "wb") as f:
                f.write(b"x")
            ids[name] = s.create_item("https://example.com/" + name, state=st.DONE, title=name,
                                      file_path=path, category="Video")
        ids["pending"] = s.create_item("https://example.com/p", state=st.PENDING, title="pending")
        saved = (st.SCHEMA_VERSION, list(st.MIGRATIONS))
        st.SCHEMA_VERSION = 3                                  # (save_playback as schema-3 code did)
        try:
            s.save_playback(ids["partial"], 125_000, 600_000)
            s.save_playback(ids["other_partial"], 30_000, 600_000)
            s.save_playback(ids["finished"], 600_000, 600_000)
            s.save_playback(ids["short"], 2_000, 600_000)      # < MIN_RESUME_MS: kept as 0
            s.save_playback(ids["missing_partial"], 90_000, 600_000)
        finally:
            st.SCHEMA_VERSION = saved[0]
        s.transition(ids["missing_partial"], st.MISSING)
        space = s.create_space("Trips")
        s.add_to_space(ids["partial"], space)
        s.set_setting("kept", {"a": 1})
        s.close()
        return ids

    def test_only_the_plan_table_is_added_and_every_row_is_kept(self):
        self.make_schema3()
        before = v28_fixture.dump(self.db)
        self.assertEqual(before["user_version"], 3)
        s = st.Store(self.db)
        self.assertEqual(s.schema_version, 4)
        s.close()
        after = v28_fixture.dump(self.db)
        self.assertEqual(set(after["tables"]) - set(before["tables"]), {"plan_items"})
        for table, rows in before["tables"].items():
            self.assertEqual(after["tables"][table], rows, table)
        self.assertEqual(sorted(set(after["schema"]) - set(before["schema"])),
                         sorted(sql for sql in after["schema"] if "plan_items" in sql))
        self.assertEqual(v28_fixture.dump(self.db + ".bak-v3"), before)      # the copy is the old history

    def test_part_watched_downloads_are_seeded_into_continue(self):
        ids = self.make_schema3()
        st.Store(self.db).close()
        rows = plan_rows(self.db)
        self.assertEqual([r[0] for r in rows], sorted([ids["partial"], ids["other_partial"], ids["missing_partial"]]))
        for item_id, added, started, done in rows:
            self.assertIsNotNone(added)
            self.assertEqual(started, added)          # (both: when it was last played)
            self.assertIsNone(done)
        s = st.Store(self.db)
        try:
            self.assertEqual({e["id"] for e in s.plan_continue()}, {ids["partial"], ids["other_partial"]})
            self.assertEqual(s.plan_section(ids["finished"]), None)       # finished: not seeded
            self.assertEqual(s.plan_section(ids["pending"]), None)
            # file missing at the upgrade: kept, but Continue (and the Library strip) shows only what
            # can be played - until the file is found again, as before Phase 2
            s.transition(ids["missing_partial"], st.DONE)
            self.assertEqual({e["id"] for e in s.plan_continue()},
                             {ids["partial"], ids["other_partial"], ids["missing_partial"]})
        finally:
            s.close()

    def test_opening_again_changes_nothing(self):
        self.make_schema3()
        st.Store(self.db).close()
        once = v28_fixture.dump(self.db)
        st.Store(self.db).close()
        self.assertEqual(v28_fixture.dump(self.db), once)

    def test_a_failure_halfway_rolls_back_and_the_next_start_upgrades(self):
        self.make_schema3()
        before = v28_fixture.dump(self.db)
        real = st.MIGRATIONS[3]

        def dies_halfway(conn):
            conn.execute("BEGIN")
            conn.execute("CREATE TABLE plan_items (item_id INTEGER)")
            raise OSError("power cut")
        st.MIGRATIONS[3] = dies_halfway
        try:
            with self.assertRaises(st.HistoryUnavailable):
                st.Store(self.db)
        finally:
            st.MIGRATIONS[3] = real
        self.assertEqual(v28_fixture.dump(self.db), before)               # nothing half-made
        s = st.Store(self.db)
        self.assertEqual(s.schema_version, 4)
        s.close()
        self.assertEqual(len(plan_rows(self.db)), 3)

    def test_schema_3_code_refuses_the_upgraded_history_and_leaves_it(self):
        self.make_schema3()
        st.Store(self.db).close()
        upgraded = v28_fixture.dump(self.db)
        with self.assertRaises(st.StoreError) as cm:
            schema3_store(self.db)
        self.assertIn("newer", str(cm.exception))
        self.assertEqual(v28_fixture.dump(self.db), upgraded)

    def test_the_released_v280_history_upgrades(self):
        ids = v28_fixture.build(self.db, self.media)
        s = st.Store(self.db)
        try:
            self.assertEqual(s.planned_ids(), {ids["video"]})
            self.assertEqual([e["id"] for e in s.plan_continue()], [ids["video"]])
        finally:
            s.close()

    def test_foreign_key_and_cascade(self):
        ids = self.make_schema3()
        s = st.Store(self.db)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                with s._lock, s._conn:
                    s._conn.execute("INSERT INTO plan_items(item_id, added_at) VALUES (99999, 1)")
            s.remove_from_library(ids["partial"])
            self.assertNotIn(ids["partial"], s.planned_ids())
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
