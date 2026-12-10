"""
v3.0 Phase 2: the Plan screen's behaviour (vdl_ctl_plan.PlanMixin), driven
through a stand-in Root with a real history database and real files. The
widgets are stand-ins too (they record what the screen would show), so no
window is needed; tests/plan_app_check.py drives the real app with a window.
Needs Kivy (imports kivy.factory / kivy.metrics).
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("KIVY_NO_ARGS", "1")

import vdl_collect  # noqa: E402
import vdl_plan  # noqa: E402
import vdl_store  # noqa: E402

vdl_ctl_plan = None


def kivy_mixin():
    """Imported when the tests run (see test_storage_ui.kivy_mixin)."""
    try:
        import vdl_ctl_plan
    except ImportError:                 # (no Kivy: the CI unit-test job without the GUI extras)
        return None
    return vdl_ctl_plan


class W:
    """A stand-in widget: keeps its arguments, records bindings."""

    def __init__(self, *args, **kw):
        self.__dict__.update(kw)
        self.kind = type(self).__name__
        self.style = getattr(self, "style", "ghost")

    def bind(self, **kw):
        self.bound = kw

    def press(self):
        self.bound["on_release"](self)


class EmptyNote(W):
    pass


class SectionLabel(W):
    pass


class FlatButton(W):
    pass


class PlanRow(W):
    pass


class Box:
    def __init__(self):
        self.children = []

    def add_widget(self, w):
        self.children.append(w)

    def clear_widgets(self):
        self.children = []


class Search:
    height, opacity, disabled = 0, 0, True


class Ui(unittest.TestCase):
    def setUp(self):
        global vdl_ctl_plan
        vdl_ctl_plan = kivy_mixin()
        if vdl_ctl_plan is None:
            self.skipTest("needs Kivy")
        self.tmp = tempfile.TemporaryDirectory()
        self.media = os.path.join(self.tmp.name, "media")
        os.makedirs(self.media)
        history = vdl_store.Store(os.path.join(self.tmp.name, "data", "vdl.db"))
        test = self

        class Root(vdl_ctl_plan.PlanMixin):
            def __init__(self):
                self.history, self.rows, self.library_items, self.collect_items = history, {}, {}, {}
                self.said, self.sheets, self.played, self.submitted, self.tabs = [], [], [], [], []
                self.subtitle_sheets = []
                self.ids = {"plan_box": Box(), "plan_search": Search()}
                self.player_label, self.wide, self.detail_key = "In VDL", False, ""
                self._library_dirty = False
                self.collector = vdl_collect.Collector(history, os.path.join(test.tmp.name, "thumbs"),
                                                       probe=mock.Mock())

            def say(self, text, seconds=4):
                self.said.append(text)

            def _sheet(self, title, buttons, note="", on_dismiss=None):
                self.sheets.append({"title": title, "buttons": buttons, "note": note})

            def show_tab(self, name):
                self.tabs.append(name)

            def _play_safely(self, entry, from_start, choice):
                self.played.append((entry["id"], from_start))

            def _submit(self, items):
                self.submitted.append([i["id"] for i in items])

            def _mark_collect_dirty(self):
                pass

            def show_detail(self, key):
                pass

            def subtitles_menu(self, key):
                self.subtitle_sheets.append((key, self.library_items[key]["id"]))

        self.root = Root()
        fakes = mock.patch.multiple(vdl_ctl_plan, Factory=mock.Mock(EmptyNote=EmptyNote,
                                                                    SectionLabel=SectionLabel))
        widgets = mock.patch.multiple(vdl_ctl_plan.ui, PlanRow=PlanRow, FlatButton=FlatButton)
        desktop = mock.patch.object(vdl_ctl_plan.core, "IS_ANDROID", False)
        for p in (fakes, widgets, desktop):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.root.history.close()
        self.tmp.cleanup()

    # ----- helpers
    def done(self, name, category="Video"):
        path = os.path.join(self.media, name)
        with open(path, "wb") as f:
            f.write(b"x")
        return self.root.history.create_item("https://example.com/" + name, state=vdl_store.DONE, title=name,
                                             file_path=path, category=category, site="example.com")

    def screen(self):
        self.root.refresh_plan()
        return self.root.ids["plan_box"].children

    def rows(self):
        return {w.title: w for w in self.screen() if isinstance(w, PlanRow)}

    def headings(self):
        return [w.text for w in self.screen() if isinstance(w, (SectionLabel, FlatButton)) and
                getattr(w, "text", "").split("  ")[0] in ("CONTINUE", "UP NEXT", "DONE")]

    # ----- empty states
    def test_an_empty_plan_explains_itself_and_offers_the_library(self):
        widgets = self.screen()
        note = next(w for w in widgets if isinstance(w, EmptyNote))
        self.assertIn("Your Plan is empty", note.text)
        self.assertIn("Add to Up next", note.text)
        self.assertIn("Later", note.text)
        go = next(w for w in widgets if isinstance(w, FlatButton))
        self.assertEqual(go.text, "Go to Library")
        go.press()
        self.assertEqual(self.root.tabs, ["library"])
        self.assertEqual(self.root.ids["plan_search"].height, 0)            # no search box when empty

    def test_only_done_items_say_what_to_do_next(self):
        a = self.done("a.mp4")
        self.root.history.plan_mark_done(a)
        widgets = self.screen()
        self.assertEqual(self.headings(), ["DONE  (1)  -  Show"])
        self.assertTrue(any(isinstance(w, EmptyNote) and "nothing up next" in w.text for w in widgets))

    # ----- the three sections
    def test_sections_counts_and_order(self):
        a, b, c, d = self.done("A.mp4"), self.done("B.mp4"), self.done("C.mp3", "Audio"), self.done("D.mp4")
        h = self.root.history
        h.save_playback(a, 150_000, 600_000)          # Continue (VDL's player)
        h.plan_add(b)
        h.plan_add(c)                                 # Up next: B then C (order added)
        h.plan_mark_done(d)
        self.assertEqual(self.headings(), ["CONTINUE  (1)", "UP NEXT  (2)", "DONE  (1)  -  Show"])
        rows = self.rows()
        self.assertEqual(list(rows), ["A.mp4", "B.mp4", "C.mp3"])           # Done folded away
        self.assertEqual((rows["A.mp4"].action, rows["A.mp4"].action_label), ("play", "Continue"))
        self.assertEqual(rows["A.mp4"].sub, "7 min left")
        self.assertAlmostEqual(rows["A.mp4"].progress, 0.25)
        self.assertEqual((rows["B.mp4"].action_label, rows["B.mp4"].section), ("Play", vdl_plan.UP_NEXT))
        self.assertIn("added today", rows["B.mp4"].sub)
        self.root.plan_toggle_done()
        rows = self.rows()
        self.assertEqual(rows["D.mp4"].action_label, "Play again")
        self.assertIn("Finished today", rows["D.mp4"].sub)

    def test_a_planned_link_that_is_downloading_shows_its_progress(self):
        # (found on the Android emulator: Get from Up next, then the Plan refreshed with a REAL Job)
        import vdl_core
        h = self.root.history
        item = h.create_item("https://example.com/ocean.mp4", state=vdl_store.DOWNLOADING, title="Ocean")
        h.plan_add(item)
        job = vdl_core.Job(1, "https://example.com/ocean.mp4")
        job.item_id = item
        self.root.rows = {"job:1": (job, None)}
        self.assertEqual(self.rows()["Ocean"].sub, "Downloading...")
        job.percent = 42.6
        self.assertEqual(self.rows()["Ocean"].sub, "Downloading 42 %")
        self.root.rows = {}                                 # (no live job yet: still no crash)
        self.assertEqual(self.rows()["Ocean"].sub, "Downloading...")

    def test_done_shows_fifty_then_more(self):
        for n in range(vdl_plan.DONE_PAGE + 3):
            self.root.history.plan_mark_done(self.done(f"{n}.mp4"))
        self.root.plan_toggle_done()
        self.assertEqual(len(self.rows()), vdl_plan.DONE_PAGE)
        more = next(w for w in self.screen() if isinstance(w, FlatButton) and w.text == "Show more")
        more.press()
        self.assertEqual(len(self.rows()), vdl_plan.DONE_PAGE + 3)

    def test_search_appears_with_many_items_and_filters(self):
        for n in range(vdl_plan.SEARCH_FROM):
            self.root.history.plan_add(self.done(f"Lecture {n}.mp4"))
        self.root.history.plan_add(self.done("Serengeti.mp4"))
        self.screen()
        self.assertGreater(self.root.ids["plan_search"].height, 0)
        self.root.plan_search("serengeti")
        self.assertEqual(list(self.rows()), ["Serengeti.mp4"])
        self.root.plan_search("lions")
        self.assertTrue(any(isinstance(w, EmptyNote) and "matches" in w.text for w in self.screen()))

    # ----- actions
    def act(self, title, action):
        key = self.rows()[title].key
        self.root.plan_action(key, action)

    def test_continue_plays_from_the_saved_position(self):
        a = self.done("A.mp4")
        self.root.history.save_playback(a, 150_000, 600_000)
        self.rows()["A.mp4"].do_action = None                # (the button calls plan_action)
        self.act("A.mp4", "play")
        self.assertEqual(self.root.played, [(a, False)])

    def test_desktop_open_is_opened_not_progress(self):
        b = self.done("B.mp4")
        self.root.history.plan_add(b)
        self.act("B.mp4", "play")                            # desktop: the default player
        self.assertEqual(self.root.played, [(b, False)])
        row = self.rows()["B.mp4"]
        self.assertEqual(row.section, vdl_plan.CONTINUE)
        self.assertEqual(row.sub, "Opened today")
        self.assertEqual(row.progress, 0)                    # never a made-up progress bar
        self.assertEqual((row.action2, row.action2_label), ("done", "Done"))   # one tap to finish
        self.act("B.mp4", "done")
        self.assertEqual(self.root.history.plan_section(b), vdl_plan.DONE)

    def test_android_with_vdls_player_waits_for_the_player(self):
        b = self.done("B.mp4")
        self.root.history.plan_add(b)
        with mock.patch.object(vdl_ctl_plan.core, "IS_ANDROID", True):
            self.act("B.mp4", "play")
        self.assertEqual(self.root.history.plan_section(b), vdl_plan.UP_NEXT)   # the hand-back decides
        self.assertEqual(self.root.played, [(b, False)])

    def test_play_again_and_move_back(self):
        d = self.done("D.mp4")
        h = self.root.history
        h.save_playback(d, 100_000, 600_000)
        h.save_playback(d, 600_000, 600_000)                 # finished in VDL's player: Done
        self.root.plan_toggle_done()
        self.act("D.mp4", "again")
        self.assertEqual(self.root.played, [(d, True)])      # from the beginning
        self.assertNotEqual(h.plan_section(d), vdl_plan.DONE)
        h.plan_mark_done(d)
        self.act("D.mp4", "up_next")
        self.assertEqual(h.plan_section(d), vdl_plan.UP_NEXT)
        self.assertEqual(h.get_playback(d)["position_ms"], 0)

    def test_menus_offer_what_fits_each_section(self):
        a, b, d = self.done("A.mp4"), self.done("B.mp4"), self.done("D.mp4")
        h = self.root.history
        h.save_playback(a, 150_000, 600_000)
        h.plan_add(b)
        h.plan_mark_done(d)
        self.root.plan_toggle_done()
        labels = {}
        for title, row in self.rows().items():
            self.root.plan_menu(row.key)
            labels[title] = [text for text, _, _ in self.root.sheets[-1]["buttons"]]
        # (v3.0 Phase 3: Subtitles for downloaded videos, as in Library > More)
        self.assertEqual(labels["A.mp4"], ["Continue", "Play from the beginning", "Subtitles", "Mark as done",
                                           "Move to Up next", "Remove from Plan"])
        self.assertEqual(labels["B.mp4"], ["Play", "Subtitles", "Mark as done", "Remove from Plan"])
        self.assertEqual(labels["D.mp4"], ["Play again", "Subtitles", "Move to Up next", "Remove from Plan"])

    def test_remove_asks_nothing_and_keeps_the_library_entry(self):
        b = self.done("B.mp4")
        self.root.history.plan_add(b)
        self.root.plan_menu(self.rows()["B.mp4"].key)
        dict((t, cb) for t, cb, _ in self.root.sheets[-1]["buttons"])["Remove from Plan"]()
        self.assertIsNone(self.root.history.plan_section(b))
        self.assertIsNotNone(self.root.history.get(b))
        self.assertIn("still in your Library", self.root.said[-1])

    def test_missing_file(self):
        a = self.done("A.mp4")
        self.root.history.plan_add(a)
        os.remove(self.root.history.get(a)["file_path"])
        row = self.rows()["A.mp4"]
        self.assertTrue(row.missing)
        self.assertEqual((row.action, row.action_label), ("again_download", "Get again"))  # (v3.0 Phase 3)
        self.assertIn("File not found", row.sub)
        self.root.plan_menu(row.key)
        sheet = self.root.sheets[-1]
        self.assertEqual(sheet["note"], "The file was deleted or moved. Download it again, "
                                        "or remove it from your Plan.")
        labels = [t for t, _, _ in sheet["buttons"]]
        self.assertEqual(labels[0], "Download again")
        self.assertIn("Remove from Plan", labels)

    def test_download_again_keeps_the_plan_entry(self):
        # (v3.0 Phase 3 WP2) the file is gone but VDL had not noticed yet (still "done")
        h = self.root.history
        a = self.done("A.mp4")
        h.save_playback(a, 150_000, 600_000)                 # in Continue
        os.remove(h.get(a)["file_path"])
        self.act("A.mp4", "again_download")
        self.assertEqual(self.root.submitted, [[a]])
        self.assertEqual(self.root.said[-1], "Downloading again - it stays in your Plan")
        self.assertEqual(h.get(a)["state"], vdl_store.MISSING)   # recorded; the engine queues it
        self.assertEqual(h.plan_section(a), vdl_plan.CONTINUE)
        self.assertEqual(h.get_playback(a)["position_ms"], 150_000)

    def test_download_again_from_the_menu(self):
        h = self.root.history
        a = self.done("A.mp4")
        h.plan_add(a)
        os.remove(h.get(a)["file_path"])
        h.transition(a, vdl_store.MISSING, detail="file not found")
        self.root.plan_menu(self.rows()["A.mp4"].key)
        self.root.sheets[-1]["buttons"][0][1]()
        self.assertEqual(self.root.submitted, [[a]])

    def test_subtitles_in_the_menu_for_downloaded_videos_only(self):
        # (v3.0 Phase 3 WP6) the same Subtitles sheet as Library > More
        h = self.root.history
        video, audio, gone = self.done("V.mp4"), self.done("T.mp3", "Audio"), self.done("G.mp4")
        for i in (video, audio, gone):
            h.plan_add(i)
        os.remove(h.get(gone)["file_path"])
        pending = h.create_item("https://example.com/p.mp4", state=vdl_store.PENDING, title="P")
        h.plan_add(pending)

        def labels(title):
            self.root.plan_menu(self.rows()[title].key)
            return [t for t, _, _ in self.root.sheets[-1]["buttons"]]
        self.assertIn("Subtitles", labels("V.mp4"))
        for title in ("T.mp3", "G.mp4", "P"):
            self.assertNotIn("Subtitles", labels(title), title)
        self.root.plan_menu(self.rows()["V.mp4"].key)
        dict((t, f) for t, f, _ in self.root.sheets[-1]["buttons"])["Subtitles"]()
        self.assertEqual(self.root.subtitle_sheets, [(f"lib:{video}", video)])

    def test_a_missing_torrent_cannot_be_downloaded_again_here(self):
        h = self.root.history
        path = os.path.join(self.media, "linux.iso")
        t = h.create_item("magnet:?xt=urn:btih:abc", state=vdl_store.DONE, title="Linux",
                          file_path=path, category="Torrents", kind="torrent")
        h.plan_add(t)
        row = self.rows()["Linux"]
        self.assertTrue(row.missing)
        self.assertEqual(row.action, "")
        self.root.plan_menu(row.key)
        sheet = self.root.sheets[-1]
        self.assertNotIn("Download again", [x for x, _, _ in sheet["buttons"]])
        self.assertEqual(sheet["note"], "The file was deleted or moved. You can remove it from your Plan.")

    # ----- links kept for later
    def test_later_from_collect_moves_the_link_to_up_next(self):
        self.root.collector.add(["https://example.com/later.mp4"])
        (item,) = self.root.collector.items()
        self.root.collect_items["col:1"] = item
        self.root.collect_later("col:1")
        self.assertEqual(self.root.collector.items(), [])                  # left Collect
        row = self.rows()["https://example.com/later.mp4"]
        self.assertEqual((row.section, row.action, row.action_label), (vdl_plan.UP_NEXT, "get", "Get"))
        self.assertEqual(row.sub, "Not downloaded yet")
        self.act("https://example.com/later.mp4", "get")
        self.assertEqual(self.root.submitted, [[item["id"]]])
        self.assertIn("stays in your Plan", self.root.said[-1])
        self.root.collect_later("col:1")                                   # again: nothing new
        self.assertEqual(len(self.root.history.planned_ids()), 1)

    def test_later_on_something_already_downloaded_plans_the_download(self):
        a = self.done("A.mp4")
        self.root.collector.add(["https://example.com/again.mp4"])
        (item,) = self.root.collector.items()
        item = dict(item, meta={"probed": True, "duplicate": {"id": a, "file_path": "x"}})
        self.root.collect_items["col:9"] = item
        self.root.collect_later("col:9")
        self.assertEqual(self.root.history.planned_ids(), {a})
        self.assertIsNone(self.root.history.get(item["id"]))               # the second link is gone
        self.assertEqual(self.root.said[-1], "Already downloaded - added to Up next")

    def test_failed_planned_download_offers_retry(self):
        item = self.root.history.create_item("https://example.com/x.mp4", state=vdl_store.QUEUED, title="X")
        self.root.history.transition(item, vdl_store.FAILED)
        self.root.history.plan_add(item)
        row = self.rows()["X"]
        self.assertEqual((row.action, row.action_label, row.sub), ("retry", "Retry", "Download stopped"))

    # ----- the Library's way in
    def test_library_menu_button(self):
        a = self.done("A.mp4")
        key = f"lib:{a}"
        self.root.library_items[key] = self.root.history.get(a)
        text, callback, _ = self.root._plan_button(key, self.root.library_items[key])
        self.assertEqual(text, "Add to Up next")
        callback()
        self.assertEqual(self.root.history.plan_section(a), vdl_plan.UP_NEXT)
        self.assertIn("Added to Up next", self.root.said[-1])
        text, callback, _ = self.root._plan_button(key, self.root.library_items[key])
        self.assertEqual(text, "Remove from Plan")
        callback()
        self.assertIsNone(self.root.history.plan_section(a))

    def test_clear_finished_keeps_planned_items(self):
        item = self.root.history.create_item("https://example.com/x.mp4", state=vdl_store.QUEUED, title="X")
        self.root.history.transition(item, vdl_store.FAILED)
        self.assertFalse(self.root._in_plan(item))
        self.assertFalse(self.root._plan_keeps(item))      # not planned: Clear deletes it, as in 2.9.0
        self.root.history.plan_add(item)
        self.assertTrue(self.root._in_plan(item))
        self.assertFalse(self.root._in_plan(None))
        self.assertFalse(self.root._plan_keeps(None))

    def test_a_cleared_planned_failure_stays_out_of_activity_until_retried(self):
        # (audit finding: Clear in Activity did not stick - it came back at every start)
        h = self.root.history
        kept = h.create_item("https://example.com/x.mp4", state=vdl_store.QUEUED, title="X")
        h.transition(kept, vdl_store.FAILED)
        h.plan_add(kept)
        other = h.create_item("https://example.com/y.mp4", state=vdl_store.QUEUED, title="Y")
        h.transition(other, vdl_store.CANCELLED)
        h.plan_add(other)                                  # planned, but never cleared from Activity
        unplanned = h.create_item("https://example.com/z.mp4", state=vdl_store.QUEUED, title="Z")
        h.transition(unplanned, vdl_store.FAILED)
        self.assertTrue(self.root._plan_keeps(kept))       # main.Root._forget: Clear / Remove
        at_start = h.list_items(states=(vdl_store.FAILED, vdl_store.CANCELLED))
        self.assertEqual({i["id"] for i in self.root._plan_activity_items(at_start)}, {other, unplanned})
        self.assertEqual(self.rows()["X"].action, "retry")               # still in the Plan, with Retry
        h.plan_remove(kept)                                # out of the Plan: back in Activity, to clear there
        at_start = h.list_items(states=(vdl_store.FAILED, vdl_store.CANCELLED))
        self.assertEqual(len(self.root._plan_activity_items(at_start)), 3)
        h.plan_add(kept)
        with mock.patch.object(vdl_ctl_plan.core, "is_downloading", return_value=False):
            self.root.plan_action(f"plan:{kept}", "retry")
        self.assertEqual(self.root.submitted, [[kept]])
        self.assertNotIn(vdl_ctl_plan.ACTIVITY_HIDDEN, h.get(kept)["meta"] or {})   # shown again if it fails

    def test_add_to_up_next_says_continue_when_it_was_started(self):
        # (audit finding: a download with a saved position lands in Continue - the message says so)
        a = self.done("A.mp4")
        self.root.history.save_playback(a, 120_000, 600_000)
        self.root.history.plan_remove(a)                   # (played earlier, then taken out of the Plan)
        key = f"lib:{a}"
        self.root.library_items[key] = self.root.history.get(a)
        self.root.plan_from_library(key, True)
        self.assertEqual(self.root.history.plan_section(a), vdl_plan.CONTINUE)
        self.assertEqual(self.root.said[-1], "Added to your Plan - in Continue, where you stopped")

    def test_pasting_a_link_saved_for_later_points_to_the_plan(self):
        self.root.collector.add(["https://example.com/later.mp4"])
        (item,) = self.root.collector.items()
        self.root.collect_items["col:1"] = item
        self.root.collect_later("col:1")
        self.assertTrue(self.root._plan_has_links(["https://example.com/later.mp4"]))
        self.assertFalse(self.root._plan_has_links(["https://example.com/other.mp4"]))

    def test_later_on_a_playlist_keeps_its_videos_in_the_plan(self):
        # (audit finding: the playlist link was replaced by its videos and the Plan entry was lost)
        self.root.collector.add(["https://example.com/list"])
        (item,) = self.root.collector.items()
        self.root.collect_items["col:1"] = item
        self.root.collect_later("col:1")
        added_at = self.root.history.plan_get(item["id"])["added_at"]
        self.root.collector.add(["https://example.com/v2"])        # one of its videos is already in Collect
        result = {"title": "List", "site": "example.com",
                  "entries": [{"url": "https://example.com/v1", "title": "v1"},
                              {"url": "https://example.com/v2", "title": "v2"}]}
        with mock.patch.object(vdl_collect.vdl_sense, "download_thumbnail", return_value=None):
            self.root.collector._expand(self.root.history.get(item["id"]), result)
        self.assertIsNone(self.root.history.get(item["id"]))
        plan = {e["url"]: e for e in self.root.history.plan_entries()}
        self.assertEqual(set(plan), {"https://example.com/v1", "https://example.com/v2"})
        self.assertEqual({e["plan_added_at"] for e in plan.values()}, {added_at})   # keeps its place
        self.assertEqual(self.root.collector.items(), [])                         # nothing back in Collect

    def test_folded_done_entries_are_not_worked_out(self):
        # (audit finding: every 2 s each Done row was built - with file checks - though folded away)
        for n in range(5):
            self.root.history.plan_mark_done(self.done(f"{n}.mp4"))
        self.root.history.plan_add(self.done("next.mp4"))
        with mock.patch.object(self.root, "_plan_row", wraps=self.root._plan_row) as row:
            self.screen()
        self.assertEqual(row.call_count, 1)                # Up next only; Done is folded
        self.assertEqual(self.headings(), ["UP NEXT  (1)", "DONE  (5)  -  Show"])

    def test_a_torrent_folder_is_searched_once_in_a_while(self):
        folder = os.path.join(self.media, "Big torrent")
        os.makedirs(folder)
        for name, size in (("small.txt", 1), ("movie.mkv", 100)):
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"x" * size)
        with mock.patch.object(vdl_ctl_plan.vdl_files, "main_file", wraps=vdl_ctl_plan.vdl_files.main_file) as mf:
            first = self.root._plan_main_file(folder)
            again = self.root._plan_main_file(folder)
            plain = self.root._plan_main_file(os.path.join(folder, "movie.mkv"))
        self.assertEqual(first, again)
        self.assertTrue(first.endswith("movie.mkv"))
        self.assertTrue(plain.endswith("movie.mkv"))
        self.assertEqual(mf.call_count, 1)                 # (a plain file needs no search)


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class RealApp(unittest.TestCase):
    """The real desktop app, buttons pressed as a person would (tests/plan_app_check.py)."""

    @classmethod
    def setUpClass(cls):
        import json
        import subprocess
        with tempfile.TemporaryDirectory() as home:
            out = os.path.join(home, "plan.json")
            env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                       KIVY_HOME=os.path.join(home, ".kivy"), TZ="UTC", KIVY_NO_ARGS="1")
            run = subprocess.run([sys.executable, os.path.join(HERE, "plan_app_check.py"), out],
                                 env=env, capture_output=True, text=True, timeout=180)
            cls.log = run.stdout + run.stderr
            cls.code = run.returncode
            cls.out = json.load(open(out)) if os.path.exists(out) else {}
        cls.steps = {s["name"]: s for s in cls.out.get("steps", [])}

    def plan(self, step):
        return [(r["row"], r["section"], r["button"]) for r in self.steps[step]["plan"] if "row" in r]

    def test_the_app_ran_cleanly(self):
        self.assertEqual(self.code, 0, self.log[-4000:])
        self.assertNotIn("Traceback", self.log, self.log[-4000:])
        self.assertFalse(self.out.get("errors"))

    def test_collect_is_still_the_start_and_plan_is_beside_it(self):
        start = self.steps["start"]
        self.assertEqual((start["tab"], start["title"], start["schema"]), ("collect", "Collect", 4))
        # (v3.1: Live TV is its own destination, between Collect and Plan)
        self.assertEqual(start["tab_buttons"], ["Collect", "Live TV", "Plan", "Activity", "Library"])
        self.assertEqual(start["side_nav"], ["Collect", "Live TV", "Plan", "Activity", "Library", "Settings"])
        self.assertEqual(self.out["back"], [True, "collect", False])         # Back still goes to Collect

    def test_journeys(self):
        self.assertEqual(self.steps["later"]["collect_after"], [])           # Later: left Collect
        self.assertEqual(self.plan("plan"), [("Serengeti migration", "continue", "Continue"),
                                             ("Watch later clip", "up_next", "Get")])
        lib = self.steps["add_from_library"]
        self.assertIn("Add to Up next", lib["actions"])
        self.assertIn("Remove from Plan", lib["actions_after"])
        self.assertEqual(lib["continue_strip"], 1)                           # Library strip = Plan Continue
        self.assertEqual(self.plan("plan_again")[-1], ("Taarab live", "up_next", "Play"))
        opened = self.steps["open_and_done"]
        self.assertEqual(opened["opened"], {"sub": "Opened today", "section": "continue", "button2": "Done"})
        self.assertEqual(opened["files_opened"], ["Taarab live.mp3"])
        done = self.steps["done_section"]
        self.assertEqual(self.plan("done_section")[-1], ("Taarab live", "done", "Play again"))
        self.assertEqual(done["menu"], [["Taarab live", "Play again", "Move to Up next", "Remove from Plan"]])

    def test_phone_layout(self):
        narrow = self.steps["narrow_plan"]
        self.assertFalse(narrow["wide"])
        self.assertEqual((narrow["tab"], narrow["title"]), ("plan", "Plan"))
        self.assertEqual(len(self.plan("narrow_plan")), 3)
        # (found on the Android emulator: the Later chip was hidden under Get / Remove on a phone)
        self.assertEqual(self.out["narrow_row"], {"later_inside": True, "chip_shortened": True,
                                                  "chip_inside": True})


if __name__ == "__main__":
    unittest.main()
