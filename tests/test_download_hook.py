"""v2.7.0 audit L2: a failure in the post-download subtitle step never affects
the finished download, and the "Ready" notification is still sent.
Needs a display (main.py loads Kivy); skipped on headless CI runners."""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class SubtitleHook(unittest.TestCase):
    def test_subtitle_failure_still_notifies(self):
        import main
        import vdl_core as core
        job = types.SimpleNamespace(status=core.DONE, title="Clip", _notified=False)
        root = types.SimpleNamespace(notify=True, _library_dirty=False, _say_soon=lambda t: None)

        def broken(j):
            raise RuntimeError("subtitle site down")
        root._subtitles_after_download = broken
        with mock.patch.object(main, "notify_finished") as notified:
            main.Root._job_changed(root, job)          # must not raise
        notified.assert_called_once_with(job)
        self.assertTrue(root._library_dirty)
        self.assertEqual(job.status, core.DONE)


if __name__ == "__main__":
    unittest.main()
