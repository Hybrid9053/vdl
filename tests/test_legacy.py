"""v2.7.0 one-time import of older downloads (vdl_legacy + Store.import_legacy). Offline."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_legacy  # noqa: E402
import vdl_store as st  # noqa: E402


class Discover(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "VDL")
        os.makedirs(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data=b"x" * 100, mtime=None):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def test_finds_downloads_and_skips_the_rest(self):
        self.put("Talk [abc123].mp4", mtime=1000)
        self.put("Song [xyz].m4a", mtime=2000)
        self.put("notes.pdf", mtime=500)
        for skip in ("Talk [abc123].en.srt", "a.mp4.part", "b.part-137.mp4", "c.f137.mp4", "d.ytdl",
                     ".hidden.mp4", "x.jpg", "e.aria2", ".downloaded.txt"):
            self.put(skip)
        self.put("empty.mp4", data=b"")
        self.put("Some torrent/file1.bin")
        os.makedirs(os.path.join(self.dir, "emptydir"))
        found = vdl_legacy.discover(self.dir)
        names = {os.path.basename(e["path"]): e for e in found}
        self.assertEqual(set(names), {"Talk [abc123].mp4", "Song [xyz].m4a", "notes.pdf", "Some torrent"})
        talk = names["Talk [abc123].mp4"]
        self.assertEqual((talk["title"], talk["category"], talk["kind"], talk["size"]), ("Talk", "Video", "video", 100))
        self.assertEqual(names["Song [xyz].m4a"]["category"], "Audio")
        self.assertEqual(names["notes.pdf"]["category"], "Files")
        self.assertEqual(names["Some torrent"]["category"], "Torrents")
        self.assertEqual(found[0]["title"], "Some torrent")          # newest first

    def test_archive_gives_the_source(self):
        self.put("Talk [abc123].mp4")
        archive = os.path.join(self.tmp.name, ".downloaded.txt")
        with open(archive, "w") as fh:
            fh.write("youtube abc123\ntiktok 999\nbroken line here\n")
        e = vdl_legacy.discover(self.dir, archive_path=archive)[0]
        self.assertEqual((e["site"], e["source_key"]), ("Youtube", "Youtube:abc123"))
        self.assertEqual(vdl_legacy.read_archive("/nope"), {})

    def test_missing_folder(self):
        self.assertEqual(vdl_legacy.discover(os.path.join(self.tmp.name, "nope")), [])

    def test_import_is_repeat_safe_and_never_touches_files(self):
        a = self.put("Talk [abc123].mp4")
        self.put("Song [xyz].m4a")
        store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        known = store.create_item("https://y/1", state=st.DONE, title="Known", file_path=a)
        before = {n: os.stat(os.path.join(self.dir, n)).st_mtime for n in os.listdir(self.dir)}
        found = vdl_legacy.discover(self.dir, store.known_paths())
        self.assertEqual([os.path.basename(e["path"]) for e in found], ["Song [xyz].m4a"])
        self.assertEqual(store.import_legacy(found), 1)
        self.assertEqual(store.import_legacy(found), 0)                       # twice: nothing new
        self.assertEqual(vdl_legacy.discover(self.dir, store.known_paths()), [])
        lib = store.library()
        self.assertEqual(sorted(i["title"] for i in lib), ["Known", "Song"])
        self.assertEqual(store.get(known)["title"], "Known")
        self.assertEqual(before, {n: os.stat(os.path.join(self.dir, n)).st_mtime for n in os.listdir(self.dir)})
        store.close()

    def test_summary(self):
        mk = lambda c: {"category": c}  # noqa: E731
        self.assertEqual(vdl_legacy.summary([mk("Video")] * 2 + [mk("Audio")] + [mk("Files")]),
                         "2 videos, 1 audio file and 1 other download")
        self.assertEqual(vdl_legacy.summary([mk("Video")]), "1 video")
        self.assertEqual(vdl_legacy.summary([]), "")


if __name__ == "__main__":
    unittest.main()
