"""Desktop torrents as fast as on the phone: one warm aria2 for the whole app
session (not a cold one per batch), and aria2 keeps looking for more peers."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core      # noqa: E402
import vdl_torrent           # noqa: E402


def launch_args():
    """The command line Aria2.start() would run (without running it)."""
    seen = {}

    def fake_popen(args, env, err, timeout):
        seen["args"] = args
        raise RuntimeError("stop here")
    with tempfile.TemporaryDirectory() as d, \
            mock.patch.object(vdl_torrent, "_popen_with_timeout", fake_popen):
        try:
            vdl_torrent.Aria2("aria2c", d, d).start()
        except RuntimeError:
            pass
    return seen["args"]


class PeerSearch(unittest.TestCase):
    def test_keeps_asking_for_peers(self):
        # aria2's default (50K) stops looking for more peers as soon as a torrent
        # passes 50 KB/s, which leaves it on a handful of peers
        self.assertIn("--bt-request-peer-speed-limit=10M", launch_args())

    def test_several_trackers(self):
        arg = [a for a in launch_args() if a.startswith("--bt-tracker=")][0]
        trackers = arg.split("=", 1)[1].split(",")
        self.assertGreaterEqual(len(trackers), 8)
        self.assertEqual(len(trackers), len(set(trackers)))
        self.assertTrue(all(t.startswith(("udp://", "http://", "https://")) for t in trackers))


class SharedOnDesktopApp(unittest.TestCase):
    def manager(self, d):
        return core.DownloadManager(d, jobs=1, state_dir=d)

    def test_app_session_uses_the_shared_aria2(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(core, "SHARE_ARIA2", True), \
                mock.patch.object(core, "shared_aria2", return_value="shared") as shared, \
                mock.patch.object(core, "_new_aria2") as new:
            self.assertEqual(self.manager(d)._get_aria2(), "shared")
            shared.assert_called_once()
            new.assert_not_called()

    def test_cli_keeps_its_own_aria2(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(core, "SHARE_ARIA2", False), \
                mock.patch.object(core, "shared_aria2") as shared, \
                mock.patch.object(core, "_new_aria2", return_value="own"):
            self.assertEqual(self.manager(d)._get_aria2(), "own")
            shared.assert_not_called()

    def test_batch_end_leaves_the_shared_aria2_running(self):
        aria2 = mock.Mock()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "SHARE_ARIA2", True):
            m = self.manager(d)
            m._aria2 = aria2
            m.run([])
        aria2.stop.assert_not_called()

    def test_batch_end_stops_a_private_aria2(self):
        aria2 = mock.Mock()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "SHARE_ARIA2", False):
            m = self.manager(d)
            m._aria2 = aria2
            m.run([])
        aria2.stop.assert_called_once()

    def test_stop_shared(self):
        a = mock.Mock()
        with mock.patch.object(core, "_SHARED_ARIA2", a):
            core.stop_shared_aria2()
            a.stop.assert_called_once()
            self.assertIsNone(core._SHARED_ARIA2)
        core.stop_shared_aria2()          # nothing running: no error

    def test_default_is_shared_only_on_android(self):
        self.assertEqual(core.SHARE_ARIA2, core.IS_ANDROID)


if __name__ == "__main__":
    unittest.main()
