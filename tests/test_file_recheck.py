"""
v3.0 Phase 3 WP5: files deleted or put back while VDL runs are noticed when
the Library or Plan is opened (and when VDL comes back), at most once a minute.
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store  # noqa: E402


class Throttle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = vdl_store.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.addCleanup(self.store.close)
        self.path = os.path.join(self.tmp.name, "a.mp4")
        with open(self.path, "wb") as f:
            f.write(b"x")
        self.item = self.store.create_item("https://example.com/a.mp4", state=vdl_store.DONE,
                                           title="A", file_path=self.path)

    def test_at_most_once_a_minute(self):
        s = self.store
        self.assertEqual(s.check_files_if_due(now=1000), [])          # first check: nothing changed
        os.remove(self.path)
        self.assertEqual(s.check_files_if_due(now=1030), [])          # too soon: not checked
        self.assertEqual(s.get(self.item)["state"], vdl_store.DONE)
        self.assertEqual(s.check_files_if_due(now=1061), [self.item])  # a minute later
        self.assertEqual(s.get(self.item)["state"], vdl_store.MISSING)
        with open(self.path, "wb") as f:                             # put back (SD card)
            f.write(b"x")
        self.assertEqual(s.check_files_if_due(now=1122), [self.item])
        self.assertEqual(s.get(self.item)["state"], vdl_store.DONE)

    def test_the_start_up_check_counts(self):
        with mock.patch.object(vdl_store.time, "time", return_value=5000):
            self.store.check_files()
        self.assertIsNone(self.store.check_files_if_due(now=5010) or None)   # throttled
        os.remove(self.path)
        self.assertEqual(self.store.check_files_if_due(now=5010), [])


class WhileDownloadsRun(unittest.TestCase):
    """
    (Phase 3 final audit M1) The check runs on a thread while the user can tap
    Get again: an entry that changed state after the check listed it is left
    alone, and it never stops the check of the others.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = vdl_store.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.addCleanup(self.store.close)

    def _item(self, name, state):
        path = os.path.join(self.tmp.name, name)
        item = self.store.create_item(f"https://example.com/{name}", state=vdl_store.DONE,
                                      title=name, file_path=path)
        if state == vdl_store.MISSING:
            self.store.transition(item, vdl_store.MISSING, detail="file not found")
        return item, path

    def _while_listing(self, act):
        """Run act() right after the check took its list (the race window)."""
        real = self.store.list_items

        def listed(*a, **k):
            rows = real(*a, **k)
            act()
            return rows
        return mock.patch.object(self.store, "list_items", side_effect=listed)

    def _start_download_again(self, item, path):
        s = self.store
        for state in (vdl_store.QUEUED, vdl_store.STARTING, vdl_store.DOWNLOADING):
            s.transition(item, state)
        with open(path, "wb") as f:                # aria2 writes under the final name
            f.write(b"partial")

    def test_a_running_download_again_is_not_marked_done(self):
        item, path = self._item("film.mp4", vdl_store.MISSING)
        with self._while_listing(lambda: self._start_download_again(item, path)):
            self.assertEqual(self.store.check_files(), [])
        self.assertEqual(self.store.get(item)["state"], vdl_store.DOWNLOADING)
        self.assertNotIn("file found again", [e["detail"] for e in self.store.events(item)])

    def test_an_entry_requeued_meanwhile_does_not_stop_the_others(self):
        s = self.store
        moved, _ = self._item("moved.mp4", vdl_store.DONE)            # listed as done, no file
        other, _ = self._item("other.mp4", vdl_store.DONE)            # no file either

        def get_again():
            s.transition(moved, vdl_store.MISSING, detail="file not found")
            s.transition(moved, vdl_store.QUEUED, detail="download again")
        with self._while_listing(get_again):
            changed = s.check_files()
        self.assertEqual(changed, [other])
        self.assertEqual(s.get(moved)["state"], vdl_store.QUEUED)
        self.assertEqual(s.get(other)["state"], vdl_store.MISSING)

    def test_transition_if_moves_only_from_the_expected_state(self):
        s = self.store
        item, _ = self._item("a.mp4", vdl_store.MISSING)
        self.assertFalse(s.transition_if(item, vdl_store.DONE, vdl_store.MISSING, detail="x"))
        self.assertEqual(s.get(item)["state"], vdl_store.MISSING)
        self.assertTrue(s.transition_if(item, vdl_store.MISSING, vdl_store.DONE, detail="file found again"))
        self.assertEqual(s.get(item)["state"], vdl_store.DONE)
        self.assertFalse(s.transition_if(10_000, vdl_store.DONE, vdl_store.MISSING))   # gone


class Root(unittest.TestCase):
    """LibraryMixin.recheck_files: background check, refresh only when something changed."""

    def setUp(self):
        os.environ.setdefault("KIVY_NO_ARGS", "1")
        try:
            import vdl_ctl_library
        except ImportError:
            self.skipTest("needs Kivy")
        self.lib = vdl_ctl_library
        test = self

        class R(vdl_ctl_library.LibraryMixin):
            def __init__(self):
                self.history = mock.Mock()
                self.tab, self._library_dirty = "plan", False
                self.refreshed = []

            def _refresh_library(self):
                self.refreshed.append("library")

            def refresh_plan(self):
                self.refreshed.append("plan")

        self.root = R()
        # run the "background" work at once, on this thread
        p = mock.patch.object(vdl_ctl_library, "_in_background",
                              side_effect=lambda work, done: done(work(), None))
        p.start()
        self.addCleanup(p.stop)

    def test_refreshes_the_open_tab_when_something_changed(self):
        self.root.history.check_files_if_due.return_value = [3]
        self.root.recheck_files()
        self.assertTrue(self.root._library_dirty)
        self.assertEqual(self.root.refreshed, ["plan"])

    def test_nothing_changed_nothing_redrawn(self):
        self.root.history.check_files_if_due.return_value = []
        self.root.recheck_files()
        self.assertEqual(self.root.refreshed, [])
        self.assertFalse(self.root._library_dirty)

    def test_a_failed_check_is_quiet(self):
        self.root.history.check_files_if_due.side_effect = OSError("card removed")
        with mock.patch.object(self.lib, "_in_background",
                               side_effect=lambda work, done: done(None, OSError("card removed"))):
            self.root.recheck_files()
        self.assertEqual(self.root.refreshed, [])

    def test_no_history_no_check(self):
        self.root.history = None
        self.root.recheck_files()
        self.assertEqual(self.root.refreshed, [])


if __name__ == "__main__":
    unittest.main()
