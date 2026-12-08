"""
v3.0 Phase 3 WP1 (Python side): the player writes its hand-back a few
seconds after VDL has come back (seen on the emulator), so VDL looks again
shortly after resuming and redraws the open screen when a position arrived.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_player  # noqa: E402
import vdl_plan  # noqa: E402
import vdl_store  # noqa: E402


class LateHandBack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = vdl_store.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.addCleanup(self.store.close)
        path = os.path.join(self.tmp.name, "a.mp4")
        open(path, "wb").close()
        self.item = self.store.create_item("https://example.com/a.mp4", state=vdl_store.DONE,
                                           title="A", file_path=path)
        self.folder = os.path.join(self.tmp.name, "playback")
        os.makedirs(self.folder)

    def write(self, pos, dur=59_000):
        with open(os.path.join(self.folder, f"{self.item}.json"), "w") as f:
            json.dump({"key": str(self.item), "position_ms": pos, "duration_ms": dur,
                       "subtitle": "", "error": ""}, f)

    def test_a_hand_back_written_after_the_first_look_is_applied_by_the_next(self):
        self.store.plan_add(self.item)
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.folder), 0)   # (VDL resumed first)
        self.write(11_000)                                                         # the player, 4 s later
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.folder), 1)
        entry = next(e for e in self.store.plan_entries() if e["id"] == self.item)
        self.assertEqual(vdl_plan.section(entry), vdl_plan.CONTINUE)
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.folder), 0)   # handled once

    def test_pause_then_stop_writes_save_the_later_position(self):
        self.write(10_000)              # onPause
        self.write(12_000)              # onStop (same file, overwritten)
        vdl_player.apply_hand_backs(self.store, self.folder)
        self.assertEqual(self.store.get_playback(self.item)["position_ms"], 12_000)


class RecheckTimes(unittest.TestCase):
    def test_covers_the_delay_seen_on_the_emulator(self):
        times = vdl_plan.HAND_BACK_RECHECKS
        self.assertEqual(list(times), sorted(times))
        self.assertGreater(times[-1], 6.2 * 2)          # (6.2 s measured on API 34; margin for slower phones)
        self.assertLessEqual(len(times), 5)             # a few cheap looks, not polling


class Redraw(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("KIVY_NO_ARGS", "1")
        try:
            import vdl_ctl_library
        except ImportError:
            self.skipTest("needs Kivy")
        self.lib = vdl_ctl_library

        class R(vdl_ctl_library.LibraryMixin):
            def __init__(self):
                self.history = mock.Mock()
                self.tab, self._library_dirty, self.refreshed = "plan", False, []

            def _refresh_library(self):
                self.refreshed.append("library")

            def refresh_plan(self):
                self.refreshed.append("plan")

        self.root = R()
        app = mock.patch.object(vdl_ctl_library.App, "get_running_app",
                                return_value=mock.Mock(user_data_dir=tempfile.gettempdir()))
        app.start()
        self.addCleanup(app.stop)

    def test_the_open_screen_is_redrawn_when_a_position_arrived(self):
        with mock.patch.object(self.lib.vdl_player, "apply_hand_backs", return_value=1):
            self.root.apply_player_results()
        self.assertTrue(self.root._library_dirty)
        self.assertEqual(self.root.refreshed, ["plan"])
        self.root.tab = "library"
        with mock.patch.object(self.lib.vdl_player, "apply_hand_backs", return_value=1):
            self.root.apply_player_results()
        self.assertEqual(self.root.refreshed, ["plan", "library"])

    def test_nothing_new_nothing_redrawn(self):
        with mock.patch.object(self.lib.vdl_player, "apply_hand_backs", return_value=0):
            self.root.apply_player_results()
        self.assertEqual(self.root.refreshed, [])


if __name__ == "__main__":
    unittest.main()
