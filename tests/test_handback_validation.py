"""v2.7.0 audit L1: player hand-back files are validated one by one; a bad file
never costs the others their position, and files are removed only after they
were handled. Offline."""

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


class Validation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = vdl_player.hand_back_dir(self.tmp.name)
        os.makedirs(self.dir)
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.a = self.store.create_item("https://y/1", state=st.DONE, title="A", file_path="/d/a.mp4")
        self.b = self.store.create_item("https://y/2", state=st.DONE, title="B", file_path="/d/b.mp4")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "w") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))
        time.sleep(0.01)

    def test_the_audited_batch(self):
        # (the audit's experiment: one bad subtitle value used to abort the batch and lose the rest)
        self.write("1.json", {"key": str(self.a), "position_ms": 10 ** 15, "duration_ms": -1})
        self.write("2.json", {"key": str(self.b), "position_ms": 70000, "duration_ms": 600000,
                              "subtitle": {"x": 1}})
        self.write("3.json", [1, 2])
        self.write("4.json", "x")
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 1)
        self.assertIsNone(self.store.get_playback(self.a))                    # absurd position rejected
        pb = self.store.get_playback(self.b)
        self.assertEqual((pb["position_ms"], pb["subtitle"]), (70000, None))  # position kept, bad subtitle dropped
        self.assertEqual(os.listdir(self.dir), [])

    def test_field_checks(self):
        p = vdl_player.parse_hand_back
        ok = {"key": "5", "position_ms": 1000, "duration_ms": 9000, "subtitle": "sw", "error": ""}
        self.assertEqual(p(ok)["position_ms"], 1000)
        for bad in ({**ok, "key": True}, {**ok, "key": "1.5"}, {**ok, "key": None}, {**ok, "position_ms": -1},
                    {**ok, "position_ms": "100"}, {**ok, "position_ms": float("nan")}, {**ok, "position_ms": True},
                    {**ok, "position_ms": 10 ** 12}, {**ok, "position_ms": 500000, "duration_ms": 9000}):
            self.assertIsNone(p(bad), bad)
        self.assertIsNone(p({**ok, "subtitle": "x" * 500})["subtitle"])
        self.assertIsNone(p({**ok, "subtitle": "a\nb"})["subtitle"])
        self.assertIsNone(p({**ok, "duration_ms": "long"})["duration_ms"])
        self.assertEqual(p({**ok, "key": 5})["item_id"], 5)

    def test_a_failed_save_keeps_the_file_and_the_others_continue(self):
        self.write("1.json", {"key": str(self.a), "position_ms": 70000, "duration_ms": 600000})
        self.write("2.json", {"key": str(self.b), "position_ms": 80000, "duration_ms": 600000})
        real = self.store.save_playback

        def flaky(item_id, *args, **kw):
            if item_id == self.a:
                raise st.sqlite3.OperationalError("database or disk is full")
            return real(item_id, *args, **kw)
        with mock.patch.object(self.store, "save_playback", side_effect=flaky):
            self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 1)
        self.assertEqual(os.listdir(self.dir), ["1.json"])                    # kept for the next try
        self.assertEqual(self.store.get_playback(self.b)["position_ms"], 80000)
        self.assertEqual(vdl_player.apply_hand_backs(self.store, self.dir), 1)  # next time it works
        self.assertEqual(self.store.get_playback(self.a)["position_ms"], 70000)
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
