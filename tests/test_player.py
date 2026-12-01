"""v2.7.0 player hand-off (vdl_player): extras sent to the Android player and positions read back. Offline."""

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_player  # noqa: E402
import vdl_store as st  # noqa: E402


class Extras(unittest.TestCase):
    def test_everything_is_a_plain_string(self):
        ex = vdl_player.player_extras(7, "/d/Clip [abc].mp4", title="Clip", start_ms=12345.6,
                                      subtitles=[{"path": "/d/Clip [abc].en.vtt", "language": "en",
                                                  "label": "English (from YouTube)"},
                                                 {"path": "/d/Clip [abc].sw.ass", "language": "sw",
                                                  "label": "Swahili (file)"}],
                                      lang="sw", subtitle_choice="off", share_uri="content://x/1")
        self.assertTrue(all(isinstance(v, str) for v in ex.values()))
        self.assertEqual((ex["key"], ex["start_ms"], ex["lang"], ex["subtitle"]), ("7", "12345", "sw", "off"))
        self.assertEqual(ex["subs"].split("\n"), ["/d/Clip [abc].en.vtt", "/d/Clip [abc].sw.ass"])
        self.assertEqual(ex["sub_labels"].split("\n"), ["English (from YouTube)", "Swahili (file)"])
        self.assertEqual(ex["share_uri"], "content://x/1")

    def test_defaults_and_unsafe_paths(self):
        ex = vdl_player.player_extras(1, "/d/a.mp4", subtitles=[{"path": "/d/bad\nname.srt"}])
        self.assertEqual((ex["subs"], ex["title"], ex["start_ms"], ex["share_uri"]), ("", "a.mp4", "0", ""))

    def test_what_plays_in_vdl(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("v.mp4", "song.mp3", "data.zip", "show.MKV"):
                open(os.path.join(d, name), "wb").close()
            self.assertTrue(vdl_player.can_play_in_vdl(os.path.join(d, "v.mp4")))
            self.assertTrue(vdl_player.can_play_in_vdl(os.path.join(d, "song.mp3")))
            self.assertTrue(vdl_player.can_play_in_vdl(os.path.join(d, "show.MKV")))
            self.assertFalse(vdl_player.can_play_in_vdl(os.path.join(d, "data.zip")))
            self.assertFalse(vdl_player.can_play_in_vdl(None))

    def test_desktop_plays_in_the_default_player(self):
        with mock.patch.object(vdl_player.vdl_files, "open_file") as open_file:
            vdl_player.play_elsewhere("/d/v.mp4")
        open_file.assert_called_once_with("/d/v.mp4")


class HandBack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = vdl_player.hand_back_dir(self.tmp.name)
        os.makedirs(self.dir)
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def write(self, name, data, raw=None):
        with open(os.path.join(self.dir, name), "w") as fh:
            fh.write(raw if raw is not None else json.dumps(data))
        time.sleep(0.01)

    def test_positions_are_saved_once_and_files_removed(self):
        item = self.store.create_item("https://y/1", state=st.DONE, title="A", file_path="/d/a.mp4")
        self.write("1.json", {"key": str(item), "position_ms": 90000, "duration_ms": 600000,
                              "subtitle": "sw", "error": ""})
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 1)
        pb = self.store.get_playback(item)
        self.assertEqual((pb["position_ms"], pb["duration_ms"], pb["subtitle"]), (90000, 600000, "sw"))
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 0)      # read once

    def test_broken_or_foreign_files_are_ignored(self):
        item = self.store.create_item("https://y/1", state=st.DONE, title="A")
        self.write("bad.json", None, raw="{not json")
        self.write("nokey.json", {"position_ms": 5})
        self.write("gone.json", {"key": "9999", "position_ms": 90000, "duration_ms": 600000})
        self.write("x.txt", None, raw="ignored")
        self.write("ok.json", {"key": str(item), "position_ms": 70000, "duration_ms": -1})
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 1)
        self.assertEqual(self.store.get_playback(item)["duration_ms"], None)
        self.assertEqual(sorted(os.listdir(self.dir)), ["x.txt"])

    def test_a_failed_start_keeps_the_old_position(self):
        item = self.store.create_item("https://y/1", state=st.DONE, title="A")
        self.store.save_playback(item, 120000, 600000)
        self.write("1.json", {"key": str(item), "position_ms": 0, "duration_ms": -1,
                              "error": "ERROR_CODE_DECODING_FAILED"})
        vdl_player.apply_hand_backs(self.store, self.dir)
        self.assertEqual(self.store.get_playback(item)["position_ms"], 120000)

    def test_newest_hand_back_wins(self):
        item = self.store.create_item("https://y/1", state=st.DONE, title="A")
        self.write("1.json", {"key": str(item), "position_ms": 60000, "duration_ms": 600000})
        os.rename(os.path.join(self.dir, "1.json"), os.path.join(self.dir, "zz-older.json"))
        os.utime(os.path.join(self.dir, "zz-older.json"), (1, 1))
        self.write("1.json", {"key": str(item), "position_ms": 300000, "duration_ms": 600000})
        vdl_player.apply_hand_backs(self.store, self.dir)
        self.assertEqual(self.store.get_playback(item)["position_ms"], 300000)

    def test_missing_folder(self):
        self.assertEqual(vdl_player.read_hand_backs(os.path.join(self.tmp.name, "nope")), [])


if __name__ == "__main__":
    unittest.main()
