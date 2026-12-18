"""v2.7.0 Library pictures (vdl_thumbs): made once, in order of preference, offline. """

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store as st  # noqa: E402
import vdl_thumbs  # noqa: E402

JPEG = b"\xff\xd8\xff" + b"x" * 400


class Make(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "library_thumbs")
        self.video = os.path.join(self.tmp.name, "v.mp4")
        open(self.video, "wb").write(b"v" * 1000)

    def tearDown(self):
        self.tmp.cleanup()

    def no_download(self, url, path):
        raise AssertionError("should not download")

    def test_preview_picture_is_copied_first(self):
        preview = os.path.join(self.tmp.name, "p.jpg")
        open(preview, "wb").write(JPEG)
        item = {"id": 3, "meta": {"thumb": preview}, "thumbnail_url": "https://x/t.jpg", "file_path": self.video}
        path = vdl_thumbs.make(item, self.dir, download=self.no_download, frame=self.no_download)
        self.assertEqual(path, os.path.join(self.dir, "3.jpg"))
        self.assertEqual(open(path, "rb").read(), JPEG)
        self.assertTrue(os.path.exists(preview))            # the original stays

    def test_then_source_thumbnail_then_frame(self):
        calls = []

        def download(url, path):
            calls.append("download")
            return None

        def frame(video, path):
            calls.append("frame")
            open(path, "wb").write(JPEG)
            return path
        item = {"id": 4, "meta": {"thumb": "/gone.jpg"}, "thumbnail_url": "https://x/t.jpg", "file_path": self.video}
        self.assertTrue(vdl_thumbs.make(item, self.dir, download=download, frame=frame))
        self.assertEqual(calls, ["download", "frame"])

    def test_a_photo_is_its_own_picture(self):           # (3.1.1)
        photo = os.path.join(self.tmp.name, "Photo by x [A].jpg")
        open(photo, "wb").write(JPEG)
        item = {"id": 6, "meta": {}, "file_path": photo}
        path = vdl_thumbs.make(item, self.dir, download=self.no_download, frame=self.no_download)
        self.assertEqual(open(path, "rb").read(), JPEG)

    def test_other_photos_are_not_read_as_video(self):     # (3.1.1) HEIC/WebP: no video frame
        photo = os.path.join(self.tmp.name, "p.heic")
        open(photo, "wb").write(b"h" * 500)
        item = {"id": 7, "meta": {}, "file_path": photo}
        self.assertIsNone(vdl_thumbs.make(item, self.dir, download=self.no_download, frame=self.no_download))

    def test_nothing_available(self):
        item = {"id": 5, "meta": {}, "file_path": "/gone.mp4"}
        self.assertIsNone(vdl_thumbs.make(item, self.dir, download=self.no_download,
                                          frame=self.no_download))

    def test_usable(self):
        self.assertEqual(vdl_thumbs.usable(None), "")
        self.assertEqual(vdl_thumbs.usable(vdl_thumbs.NONE), "")
        self.assertEqual(vdl_thumbs.usable("/gone.jpg"), "")
        self.assertEqual(vdl_thumbs.usable(self.video), self.video)


class Worker(unittest.TestCase):
    def test_made_once_and_failures_remembered(self):
        with tempfile.TemporaryDirectory() as d:
            store = st.Store(os.path.join(d, "vdl.db"))
            video = os.path.join(d, "a.mp4")
            open(video, "wb").write(b"v")
            good = store.create_item("https://y/1", state=st.DONE, title="A", file_path=video)
            bad = store.create_item("https://y/2", state=st.DONE, title="B", file_path=os.path.join(d, "b.mp4"))
            frames, changed = [], []

            def frame(v, path):
                frames.append(v)
                if v != video:
                    return None
                open(path, "wb").write(JPEG)
                return path
            maker = vdl_thumbs.Maker(store, os.path.join(d, "t"), on_change=lambda: changed.append(1),
                                     download=lambda u, p: None, frame=frame)
            open(os.path.join(d, "b.mp4"), "wb").write(b"v")
            maker.want([store.get(good), store.get(bad)])
            maker.want([store.get(good)])                  # already queued: once
            maker.wait_idle()
            self.assertTrue(store.get(good)["library_thumb"].endswith("t/%d.jpg" % good))
            self.assertEqual(store.get(bad)["library_thumb"], vdl_thumbs.NONE)
            maker.want([store.get(good), store.get(bad)])  # both done: nothing to do
            maker.wait_idle()
            self.assertEqual(len(frames), 2)
            self.assertEqual(changed, [1])
            store.close()


if __name__ == "__main__":
    unittest.main()
