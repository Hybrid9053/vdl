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
