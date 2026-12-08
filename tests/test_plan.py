"""
v3.0 Phase 2: the Plan - Continue / Up next / Done (vdl_plan.py rules and the
Store.plan_* methods in vdl_store.py). No Kivy.

One plan_items row per Library entry (never a second copy of the entry);
progress comes from the playback table. VDL's player decides: stopped
part-way -> Continue, reached the end (95 % or the last 10 s) -> Done.
"""

import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import vdl_collect  # noqa: E402
import vdl_plan  # noqa: E402
import vdl_store as st  # noqa: E402
from vdl_plan import CONTINUE, DONE, UP_NEXT  # noqa: E402


class Rules(unittest.TestCase):
    """vdl_plan.section(): the one rule, with its order of precedence."""

    def entry(self, **kw):
        base = {"id": 1, "plan_added_at": 1.0, "plan_started_at": None, "plan_done_at": None,
                "position_ms": None, "duration_ms": None, "finished": None, "last_played_at": None}
        base.update(kw)
        return base

    def test_sections(self):
        self.assertEqual(vdl_plan.section(self.entry()), UP_NEXT)
        self.assertEqual(vdl_plan.section(self.entry(position_ms=60_000, finished=0)), CONTINUE)
        self.assertEqual(vdl_plan.section(self.entry(plan_started_at=5.0)), CONTINUE)       # opened elsewhere
        self.assertEqual(vdl_plan.section(self.entry(plan_done_at=9.0)), DONE)

    def test_precedence(self):
        # done beats a part-watched position; a position beats "opened"
        self.assertEqual(vdl_plan.section(self.entry(plan_done_at=9.0, position_ms=60_000, finished=0)), DONE)
        self.assertEqual(vdl_plan.section(self.entry(position_ms=60_000, finished=0, plan_started_at=5.0)),
                         CONTINUE)
        self.assertTrue(vdl_plan.has_position(self.entry(position_ms=60_000, finished=0)))
        self.assertFalse(vdl_plan.has_position(self.entry(position_ms=0, finished=1)))
        # finished in the player with no plan date (not marked): no position -> Up next
        self.assertEqual(vdl_plan.section(self.entry(position_ms=0, finished=1)), UP_NEXT)

    def test_progress_and_time_left(self):
        e = self.entry(position_ms=150_000, duration_ms=600_000, finished=0)
        self.assertAlmostEqual(vdl_plan.progress(e), 0.25)
        self.assertEqual(vdl_plan.time_left(e), 450)
        opened = self.entry(plan_started_at=5.0, duration_ms=600_000)
        self.assertEqual(vdl_plan.progress(opened), 0.0)          # never pretends to know
        self.assertIsNone(vdl_plan.time_left(opened))

    def test_order(self):
        rows = [self.entry(id=1, plan_added_at=30.0), self.entry(id=2, plan_added_at=10.0),
                self.entry(id=3, position_ms=5000 + 1, finished=0, last_played_at=50.0),
                self.entry(id=4, plan_started_at=70.0),
                self.entry(id=5, plan_done_at=100.0), self.entry(id=6, plan_done_at=200.0)]
        out = vdl_plan.split(rows)
        self.assertEqual([e["id"] for e in out[UP_NEXT]], [2, 1])        # oldest added first
        self.assertEqual([e["id"] for e in out[CONTINUE]], [4, 3])       # most recent first
        self.assertEqual([e["id"] for e in out[DONE]], [6, 5])           # most recently finished first

    def test_matches(self):
        e = {"title": "Serengeti migration", "site": "example.com", "uploader": None, "url": "u"}
        self.assertTrue(vdl_plan.matches(e, ""))
        self.assertTrue(vdl_plan.matches(e, "serengeti EXAMPLE"))
        self.assertFalse(vdl_plan.matches(e, "serengeti lions"))

    def test_ago(self):
        now = time.mktime((2026, 12, 8, 12, 0, 0, 0, 0, -1))
        self.assertEqual(vdl_plan.ago(now - 60, now), "today")
        self.assertEqual(vdl_plan.ago(now - 86400, now), "yesterday")
        self.assertEqual(vdl_plan.ago(now - 3 * 86400, now), "3 days ago")
        self.assertEqual(vdl_plan.ago(now - 8 * 86400, now), "1 week ago")
        self.assertEqual(vdl_plan.ago(now - 20 * 86400, now), "2 weeks ago")
        self.assertRegex(vdl_plan.ago(now - 90 * 86400, now), r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(vdl_plan.ago(None, now), "")
        for damaged in (1e20, -1e20, float("inf"), float("nan")):      # (never a failure on screen)
            self.assertEqual(vdl_plan.ago(damaged, now), "", damaged)


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media = os.path.join(self.tmp.name, "media")
        os.makedirs(self.media)
        self.s = st.Store(os.path.join(self.tmp.name, "data", "vdl.db"))

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def done(self, name="a.mp4", **kw):
        path = os.path.join(self.media, name)
        with open(path, "wb") as f:
            f.write(b"x")
        return self.s.create_item("https://example.com/" + name, state=st.DONE, title=name,
                                  file_path=path, category="Video", **kw)

    def section(self, item_id):
        return self.s.plan_section(item_id)

    def count(self):
        return len(self.s.planned_ids())


class AddAndRemove(StoreCase):
    def test_add_to_up_next(self):
        a = self.done()
        self.assertIsNone(self.section(a))
        self.assertTrue(self.s.plan_add(a))
        self.assertEqual(self.section(a), UP_NEXT)

    def test_no_duplicate_entries(self):
        a = self.done()
        self.assertTrue(self.s.plan_add(a))
        self.assertFalse(self.s.plan_add(a))                # already: nothing written
        self.assertEqual(self.count(), 1)
        self.s.save_playback(a, 60_000, 600_000)
        self.assertEqual(self.count(), 1)

    def test_adding_something_that_is_not_there_is_refused(self):
        with self.assertRaises(st.StoreError):
            self.s.plan_add(999)
        with self.assertRaises(st.StoreError):
            self.s.plan_mark_done(999)
        self.assertEqual(self.count(), 0)

    def test_remove_keeps_library_file_and_position(self):
        a = self.done()
        self.s.plan_add(a)
        self.s.save_playback(a, 60_000, 600_000)
        self.s.plan_remove(a)
        self.assertIsNone(self.section(a))
        self.assertIsNotNone(self.s.get(a))                               # Library entry kept
        self.assertTrue(os.path.exists(self.s.get(a)["file_path"]))       # file kept
        self.assertEqual(self.s.get_playback(a)["position_ms"], 60_000)   # position kept
        self.assertEqual(self.s.plan_continue(), [])                      # Library strip agrees

    def test_cascade_when_the_entry_goes(self):
        a, b, c = self.done("a.mp4"), self.done("b.mp4"), self.done("c.mp4")
        for i in (a, b, c):
            self.s.plan_add(i)
        self.s.remove_from_library(a)                      # Remove from Library
        self.s.delete(b)                                   # Collect discard / Phase 1 Delete file
        self.assertEqual(self.s.planned_ids(), {c})
        with self.s._lock:
            orphans = self.s._conn.execute(
                "SELECT COUNT(*) FROM plan_items WHERE item_id NOT IN (SELECT id FROM items)").fetchone()[0]
        self.assertEqual(orphans, 0)


class Moving(StoreCase):
    def test_vdl_player_part_way_then_to_the_end(self):
        a = self.done()
        self.s.plan_add(a)
        self.s.save_playback(a, 60_000, 600_000)
        self.assertEqual(self.section(a), CONTINUE)
        self.s.save_playback(a, 591_000, 600_000)        # last 10 s: finished (existing rule)
        self.assertEqual(self.section(a), DONE)

    def test_95_percent_is_done(self):
        a = self.done()
        self.s.save_playback(a, 60_000, 1_000_000)
        self.s.save_playback(a, 950_000, 1_000_000)
        self.assertEqual(self.section(a), DONE)

    def test_part_watched_without_planning_joins_continue(self):
        a = self.done()
        self.s.save_playback(a, 60_000, 600_000)
        self.assertEqual(self.section(a), CONTINUE)
        self.assertEqual([e["id"] for e in self.s.plan_continue()], [a])

    def test_watched_straight_through_without_planning_does_not_join(self):
        a = self.done()
        self.s.save_playback(a, 600_000, 600_000)
        self.assertIsNone(self.section(a))

    def test_a_few_seconds_change_nothing(self):
        a = self.done()
        self.s.plan_add(a)
        self.s.save_playback(a, 3000, 600_000)            # < MIN_RESUME_MS: from the beginning
        self.assertEqual(self.section(a), UP_NEXT)

    def test_mark_done_by_hand(self):
        a, b = self.done("a.mp4"), self.done("b.mp4")
        self.s.plan_add(a)
        self.s.plan_mark_done(a)
        self.s.plan_mark_done(b)                         # not in the Plan yet: joins it, done
        self.assertEqual((self.section(a), self.section(b)), (DONE, DONE))

    def test_play_again(self):
        a = self.done()
        self.s.save_playback(a, 60_000, 600_000)
        self.s.save_playback(a, 600_000, 600_000)
        self.assertEqual(self.section(a), DONE)
        self.s.plan_play_again(a)
        self.assertNotEqual(self.section(a), DONE)
        self.assertEqual(self.s.get_playback(a)["position_ms"], 0)
        self.s.save_playback(a, 30_000, 600_000)          # stopped part-way again
        self.assertEqual(self.section(a), CONTINUE)
        self.s.save_playback(a, 600_000, 600_000)
        self.assertEqual(self.section(a), DONE)

    def test_partly_rewatching_a_done_item_brings_it_back_to_continue(self):
        a = self.done()
        self.s.plan_mark_done(a)
        self.s.save_playback(a, 30_000, 600_000)
        self.assertEqual(self.section(a), CONTINUE)

    def test_move_back_to_up_next_clears_the_position(self):
        a = self.done()
        self.s.save_playback(a, 60_000, 600_000)
        self.s.plan_mark_done(a)
        self.s.plan_to_up_next(a)
        self.assertEqual(self.section(a), UP_NEXT)
        self.assertEqual(self.s.get_playback(a)["position_ms"], 0)

    def test_opened_elsewhere_is_continue_without_a_position(self):
        a, b = self.done("a.mp4"), self.done("b.mp4")
        self.s.plan_add(a)
        self.s.plan_opened(a)
        self.s.plan_opened(b)                            # not in the Plan: not added
        self.assertEqual(self.section(a), CONTINUE)
        self.assertIsNone(self.section(b))
        (strip,) = self.s.plan_continue()
        self.assertEqual((strip["position_ms"], strip["duration_ms"]), (0, None))   # no fake progress
        self.s.plan_mark_done(a)
        self.s.plan_opened(a)                            # opening a done item doesn't undo Done
        self.assertEqual(self.section(a), DONE)


class DownloadsAndFiles(StoreCase):
    def test_a_planned_link_keeps_its_row_through_the_download(self):
        item = self.s.create_item("https://example.com/later.mp4", state=st.PENDING, title="Later")
        self.s.plan_add(item)
        for state in (st.QUEUED, st.STARTING, st.DOWNLOADING, st.FAILED, st.QUEUED, st.STARTING, st.DONE):
            self.s.transition(item, state)
            self.assertEqual(self.section(item), UP_NEXT, state)
        self.assertEqual(self.s.get(item)["state"], st.DONE)

    def test_missing_file_stays_in_its_section(self):
        a = self.done()
        self.s.save_playback(a, 60_000, 600_000)
        os.remove(self.s.get(a)["file_path"])
        self.s.check_files()
        self.assertEqual(self.s.get(a)["state"], st.MISSING)
        self.assertEqual(self.section(a), CONTINUE)
        self.assertEqual(self.s.plan_continue(), [])             # the Library strip shows playable ones only
        with open(self.s.get(a)["file_path"], "wb") as f:        # the file is back
            f.write(b"x")
        self.s.check_files()
        self.assertEqual([e["id"] for e in self.s.plan_continue()], [a])

    def test_one_list_for_plan_and_library_strip(self):
        a, b, c = self.done("a.mp4"), self.done("b.mp4"), self.done("c.mp4")
        self.s.save_playback(a, 60_000, 600_000)
        self.s.save_playback(b, 90_000, 600_000)
        self.s.plan_add(c)
        plan = [e["id"] for e in vdl_plan.split(self.s.plan_entries())[CONTINUE]]
        self.assertEqual([e["id"] for e in self.s.plan_continue()], plan)
        self.assertEqual(set(plan), {a, b})


class CollectLater(StoreCase):
    def test_a_planned_link_leaves_collect(self):
        c = vdl_collect.Collector(self.s, os.path.join(self.tmp.name, "thumbs"), probe=mock.Mock())
        c.add(["https://example.com/one.mp4", "https://example.com/two.mp4"])
        one, two = [i["id"] for i in c.items()]
        self.s.plan_add(one)
        self.assertEqual([i["id"] for i in c.items()], [two])
        self.assertEqual([i["id"] for i in c.ready()], [two])          # Get all: only what Collect shows
        self.assertEqual({i["id"] for i in self.s.pending()}, {one, two})   # still one record each


if __name__ == "__main__":
    unittest.main()
