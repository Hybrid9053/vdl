"""Step 5 (Library): search, category filters and the file helpers. Offline."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_files  # noqa: E402
import vdl_store as st  # noqa: E402


class LibrarySearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        add = self.store.create_item
        self.ids = {
            "lecture": add("https://y/1", state=st.DONE, title="Linear Algebra - Lecture 3", site="Youtube",
                           uploader="MIT OpenCourseWare", category="Video", file_path="/d/Linear Algebra.mp4",
                           finished_at=100),
            "podcast": add("https://s/2", state=st.DONE, title="Podcast episode 9", site="Soundcloud",
                           category="Audio", file_path="/d/ep9.mp3", finished_at=200),
            "iso": add("magnet:?xt=urn:btih:abc", state=st.DONE, title="ubuntu-24.04.iso", site=None,
                       category="Torrents", file_path="/d/ubuntu-24.04.iso", finished_at=300),
            "zip": add("https://f/3", state=st.MISSING, title="dataset_v2.zip", category="Files",
                       file_path="/d/dataset_v2.zip", finished_at=50),
            "pct": add("https://f/4", state=st.DONE, title="100% Done_ish", category="Files", finished_at=10),
            "active": add("https://y/5", state=st.DOWNLOADING, title="Lecture 4 still downloading",
                          category="Video"),
            "failed": add("https://y/6", state=st.FAILED, title="Lecture 5 failed", category="Video"),
        }

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def titles(self, **kw):
        return [i["title"] for i in self.store.library(**kw)]

    def test_only_finished_newest_first(self):
        self.assertEqual(self.titles(), ["ubuntu-24.04.iso", "Podcast episode 9", "Linear Algebra - Lecture 3",
                                         "dataset_v2.zip", "100% Done_ish"])

    def test_search_title_site_uploader_and_file_name(self):
        self.assertEqual(self.titles(query="lecture"), ["Linear Algebra - Lecture 3"])
        self.assertEqual(self.titles(query="SOUNDCLOUD"), ["Podcast episode 9"])
        self.assertEqual(self.titles(query="opencourseware"), ["Linear Algebra - Lecture 3"])
        self.assertEqual(self.titles(query="ep9.mp3"), ["Podcast episode 9"])

    def test_every_word_must_match(self):
        self.assertEqual(self.titles(query="algebra 3"), ["Linear Algebra - Lecture 3"])
        self.assertEqual(self.titles(query="algebra podcast"), [])

    def test_wildcards_are_literal(self):
        self.assertEqual(self.titles(query="100%"), ["100% Done_ish"])
        self.assertEqual(self.titles(query="e_i"), ["100% Done_ish"])     # "_" is not "any character"
        self.assertEqual(self.titles(query="%"), ["100% Done_ish"])

    def test_category_filter_and_combined(self):
        self.assertEqual(self.titles(category="Audio"), ["Podcast episode 9"])
        self.assertEqual(self.titles(category="Files"), ["dataset_v2.zip", "100% Done_ish"])
        self.assertEqual(self.titles(category="Video", query="podcast"), [])

    def test_counts(self):
        self.assertEqual(self.store.library_counts(),
                         {"All": 5, "Video": 1, "Audio": 1, "Photos": 0, "Torrents": 1, "Files": 2})


class FileHelpers(unittest.TestCase):
    def test_main_file_of_a_torrent_folder_is_the_largest(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Show", "Extras"))
            for name, size in (("Show/readme.txt", 10), ("Show/episode.mkv", 5000),
                               ("Show/Extras/trailer.mp4", 900), ("Show/episode.mkv.aria2", 99999)):
                with open(os.path.join(d, name), "wb") as f:
                    f.write(b"x" * size)
            self.assertEqual(vdl_files.main_file(os.path.join(d, "Show")), os.path.join(d, "Show", "episode.mkv"))
            single = os.path.join(d, "Show", "readme.txt")
            self.assertEqual(vdl_files.main_file(single), single)

    def test_mime_types(self):
        self.assertEqual(vdl_files.mime_type("a.mp4"), "video/mp4")
        self.assertEqual(vdl_files.mime_type("a.MKV"), "video/x-matroska")
        self.assertEqual(vdl_files.mime_type("a.m4a"), "audio/mp4")
        self.assertEqual(vdl_files.mime_type("a.unknownext"), "*/*")

    def test_missing_file_gives_a_clear_reason(self):
        with self.assertRaises(vdl_files.FileProblem) as ctx:
            vdl_files.open_file("/nonexistent/video.mp4")
        self.assertIn("deleted or moved", str(ctx.exception))
        with self.assertRaises(vdl_files.FileProblem):
            vdl_files.open_file(None)

    def test_desktop_open_and_folder(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4") as f, \
                mock.patch.object(vdl_files.subprocess, "Popen") as popen, \
                mock.patch.object(vdl_files.sys, "platform", "linux"):
            vdl_files.open_file(f.name)
            self.assertEqual(popen.call_args[0][0], ["xdg-open", f.name])
            vdl_files.show_in_folder(f.name)
            self.assertEqual(popen.call_args[0][0], ["xdg-open", os.path.dirname(f.name)])

    def test_share_is_android_only(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4") as f:
            with self.assertRaises(vdl_files.FileProblem):
                vdl_files.share_file(f.name)


if __name__ == "__main__":
    unittest.main()
