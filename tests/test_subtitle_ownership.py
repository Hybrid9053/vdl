"""v2.7.0 audit L4: subtitle files VDL made are deleted on Remove; files the user
put next to the video are only hidden, never deleted. Offline."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store as st  # noqa: E402
import vdl_subtitles as vs  # noqa: E402

SRT = "1\n00:00:01,000 --> 00:00:02,000\nHi\n"


class Ownership(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.store = st.Store(os.path.join(self.d, "vdl.db"))
        self.video = os.path.join(self.d, "Clip [a].mp4")
        open(self.video, "wb").close()
        self.item = self.store.create_item("https://y/a", state=st.DONE, title="Clip", file_path=self.video,
                                           category="Video")
        # VDL's own: a copy of a picked file (the original stays where it was)
        picked = os.path.join(self.d, "elsewhere.en.srt")
        open(picked, "w").write(SRT)
        self.picked = picked
        self.own = vs.import_file(picked, self.video, "en")
        self.store.add_subtitle(self.item, self.own, "file", "en", "srt", match="manual")
        # the user's own file next to the video
        self.users = os.path.join(self.d, "Clip [a].sw.srt")
        open(self.users, "w").write(SRT)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def offered(self):
        return {os.path.basename(s["path"]): s["vdl_file"]
                for s in vs.subtitles_for_player(self.store.item_subtitles(self.item), self.video)}

    def test_who_made_which_file(self):
        self.assertEqual(self.offered(), {"Clip [a].en.srt": True, "Clip [a].sw.srt": False})
        self.assertTrue(os.path.exists(self.picked))                        # the picked original is untouched

    def test_hiding_a_users_file_keeps_it(self):
        self.store.hide_subtitle(self.item, self.users)
        self.assertTrue(os.path.exists(self.users))
        self.assertEqual(self.offered(), {"Clip [a].en.srt": True})
        self.assertEqual(self.store.hidden_subtitle_paths(), {os.path.abspath(self.users)})

    def test_cc_mark_ignores_hidden_files(self):
        row = self.store.library()[0]
        self.assertTrue(row["has_subtitles"])
        own_id = self.store.item_subtitles(self.item)[0]["id"]
        self.store.remove_subtitle(own_id)
        self.store.hide_subtitle(self.item, self.users)
        self.assertFalse(self.store.library()[0]["has_subtitles"])

    def test_a_new_vdl_file_is_never_hidden_by_an_old_mark(self):
        self.store.hide_subtitle(self.item, self.users)
        os.remove(self.users)                                               # the user deleted it later
        self.store.add_subtitle(self.item, self.users, "uploader", "sw", "srt")   # VDL saves one there
        open(self.users, "w").write(SRT)
        self.assertEqual(self.offered().get("Clip [a].sw.srt"), True)


if __name__ == "__main__":
    unittest.main()
