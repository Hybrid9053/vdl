"""
v3.0 Phase 3 WP2: "Download again" for a download whose file was deleted or
moved. Same history entry: its Plan place, Spaces, position and subtitle
choice are kept. Web links only (decision D3).
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_plan  # noqa: E402
import vdl_store  # noqa: E402


class Rule(unittest.TestCase):
    def test_which_entries_can_be_downloaded_again(self):
        ok = vdl_plan.can_download_again
        self.assertTrue(ok({"state": vdl_store.MISSING, "url": "https://example.com/a.mp4"}))
        self.assertTrue(ok({"state": vdl_store.MISSING, "url": "http://10.0.2.2:8774/talk.mp3"}))
        self.assertTrue(ok({"state": vdl_store.DONE, "url": "https://example.com/a.mp4"}))  # not noticed yet
        self.assertFalse(ok({"state": vdl_store.MISSING, "url": "magnet:?xt=urn:btih:abc"}))
        self.assertFalse(ok({"state": vdl_store.MISSING, "url": "https://example.com/linux.torrent"}))
        self.assertFalse(ok({"state": vdl_store.MISSING, "url": "https://example.com/x", "kind": "torrent"}))
        self.assertFalse(ok({"state": vdl_store.MISSING, "url": "/sdcard/Movies/own.mp4"}))   # local file
        self.assertFalse(ok({"state": vdl_store.MISSING, "url": ""}))
        self.assertFalse(ok({"state": vdl_store.FAILED, "url": "https://example.com/a.mp4"}))  # (Retry)
        self.assertFalse(ok({"state": vdl_store.QUEUED, "url": "https://example.com/a.mp4"}))


class StoreAndEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = vdl_store.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.addCleanup(self.store.close)
        path = os.path.join(self.tmp.name, "a.mp4")
        with open(path, "wb") as f:
            f.write(b"x")
        self.item = self.store.create_item("https://example.com/a.mp4", state=vdl_store.DONE,
                                         title="A", file_path=path, category="Video")

    def test_missing_can_go_back_to_the_queue_but_done_cannot(self):
        with self.assertRaises(vdl_store.InvalidTransition):
            self.store.transition(self.item, vdl_store.QUEUED)
        self.store.transition(self.item, vdl_store.MISSING, detail="file not found")
        self.store.transition(self.item, vdl_store.QUEUED, detail="download again")
        self.assertEqual(self.store.get(self.item)["state"], vdl_store.QUEUED)

    def test_requeue_keeps_the_entry_and_skips_the_already_downloaded_check(self):
        s = self.store
        s.save_playback(self.item, 120_000, 600_000)
        s.plan_add(self.item)
        space = s.create_space("Talks")
        s.add_to_space(self.item, space)
        s.update(self.item, bytes_done=999, bytes_total=999, attempts=3)
        s.transition(self.item, vdl_store.MISSING, detail="file not found")
        m = core.DownloadManager(self.tmp.name, store=s, on_log=lambda m: None)
        job = core.Job(1, "https://example.com/a.mp4")
        self.assertTrue(m._requeue(job, s.get(self.item)))
        item = s.get(self.item)
        self.assertEqual(item["state"], vdl_store.QUEUED)
        self.assertTrue(job.force)                       # not skipped as "already downloaded"
        self.assertEqual((job.attempts, job.downloaded, job.total, job.percent), (0, 0, 0, 0))
        self.assertEqual(item["attempts"], 0)
        self.assertEqual(s.get_playback(self.item)["position_ms"], 120_000)
        self.assertIsNotNone(s.plan_section(self.item))
        self.assertIn(space, s.item_spaces(self.item))
        self.assertEqual(s.events(self.item)[-1]["detail"], "download again")

    def test_a_download_again_that_was_interrupted_is_still_not_skipped(self):
        # Found on the emulator (group B): Download again, the site is down -> automatic
        # retry; "Try now" requeued it without force, the archive said "already
        # downloaded" and the entry (Plan place, position) was deleted as skipped.
        s = self.store
        s.save_playback(self.item, 120_000, 600_000)
        s.plan_add(self.item)
        s.transition(self.item, vdl_store.MISSING, detail="file not found")
        m = core.DownloadManager(self.tmp.name, store=s, on_log=lambda m: None)
        self.assertTrue(m._requeue(core.Job(1, "https://example.com/a.mp4"), s.get(self.item)))
        s.transition(self.item, vdl_store.STARTING)
        for interrupted in (vdl_store.RETRY_WAIT, vdl_store.WAITING_NETWORK, vdl_store.FAILED,
                            vdl_store.PAUSED, vdl_store.CANCELLED):
            with self.subTest(state=interrupted):
                s.transition(self.item, interrupted)
                job = core.Job(2, "https://example.com/a.mp4")
                self.assertTrue(m._requeue(job, s.get(self.item)))
                self.assertTrue(job.force)
                s.transition(self.item, vdl_store.STARTING)
        self.assertEqual(s.get_playback(self.item)["position_ms"], 120_000)
        self.assertIsNotNone(s.plan_section(self.item))

    def test_a_first_download_keeps_the_already_downloaded_check(self):
        s = self.store
        item = s.create_item("https://example.com/b.mp4", state=vdl_store.QUEUED, title="B")
        s.transition(item, vdl_store.STARTING)
        s.transition(item, vdl_store.RETRY_WAIT)
        m = core.DownloadManager(self.tmp.name, store=s, on_log=lambda m: None)
        job = core.Job(1, "https://example.com/b.mp4")
        self.assertTrue(m._requeue(job, s.get(item)))
        self.assertFalse(job.force)


class Library(unittest.TestCase):
    """The Library row, its More menu and the action (needs Kivy, like test_plan_ui)."""

    def setUp(self):
        os.environ.setdefault("KIVY_NO_ARGS", "1")
        try:
            import vdl_ctl_library
            import vdl_ctl_plan
        except ImportError:
            self.skipTest("needs Kivy")
        self.lib = vdl_ctl_library
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        history = vdl_store.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.addCleanup(history.close)

        class Root(vdl_ctl_library.LibraryMixin, vdl_ctl_plan.PlanMixin):
            def __init__(self):
                self.history, self.library_items, self.said, self.submitted = history, {}, [], []
                self.searched = 0

            def say(self, text, seconds=4):
                self.said.append(text)

            def _submit(self, items):
                self.submitted.append([i["id"] for i in items])

            def _search_now(self):
                self.searched += 1

            def _mark_collect_dirty(self):
                pass

        self.root = Root()
        self.path = os.path.join(self.tmp.name, "talk.mp3")
        self.web = history.create_item("https://example.com/talk.mp3", state=vdl_store.DONE, title="Talk",
                                       file_path=self.path, category="Audio")
        history.transition(self.web, vdl_store.MISSING, detail="file not found")
        self.torrent = history.create_item("magnet:?xt=urn:btih:abc", state=vdl_store.DONE, title="Linux",
                                           file_path=self.path, category="Torrents", kind="torrent")
        history.transition(self.torrent, vdl_store.MISSING, detail="file not found")

    def entry(self, item_id):
        key = f"lib:{item_id}"
        self.root.library_items[key] = self.root.history.get(item_id)
        return key, self.root.library_items[key]

    def test_row_buttons(self):
        _, web = self.entry(self.web)
        _, torrent = self.entry(self.torrent)
        # (the row itself is checked in the real app: tests/test_gui_smoke.py)
        self.assertEqual(self.lib.GET_AGAIN_ACTIONS, ("Get again", "primary", "More", "ghost"))
        self.assertTrue(self.lib.vdl_plan.can_download_again(web))
        self.assertFalse(self.lib.vdl_plan.can_download_again(torrent))

    def test_more_menu_offers_download_again_first(self):
        key, web = self.entry(self.web)
        labels = [b[0] for b in self.root._item_actions(key, web)]
        self.assertEqual(labels[0], "Download again")
        self.assertIn("Remove from Library", labels)
        key, torrent = self.entry(self.torrent)
        self.assertNotIn("Download again", [b[0] for b in self.root._item_actions(key, torrent)])

    def test_get_again_downloads_into_the_same_entry(self):
        key, _ = self.entry(self.web)
        self.root.library_action(key, "Get again")
        self.assertEqual(self.root.submitted, [[self.web]])
        self.assertEqual(self.root.said[-1], "Downloading again - see Activity")
        self.assertEqual(self.root.searched, 1)                      # the row leaves the Library

    def test_a_file_that_is_back_is_not_downloaded_again(self):
        h = self.root.history
        with open(self.path, "wb") as f:
            f.write(b"x")
        item = h.create_item("https://example.com/b.mp3", state=vdl_store.DONE, title="B",
                             file_path=self.path, category="Audio")
        key, _ = self.entry(item)
        self.root.download_again(self.root.library_items[key], from_plan=False)
        self.assertEqual(self.root.submitted, [])
        self.assertEqual(h.get(item)["state"], vdl_store.DONE)


if __name__ == "__main__":
    unittest.main()
