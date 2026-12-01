"""v2.7.0 audit L3: with Wi-Fi only on and mobile data in use, Library pictures
and subtitles use no network (downloads already behave this way). Offline."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_net  # noqa: E402
import vdl_store as st  # noqa: E402
import vdl_subtitles as vs  # noqa: E402
import vdl_thumbs  # noqa: E402

JPEG = b"\xff\xd8\xff" + b"x" * 400


class Pictures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.video = os.path.join(self.tmp.name, "a.mp4")
        open(self.video, "wb").write(b"v")
        self.downloads = []

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def download(self, url, path):
        self.downloads.append(url)
        open(path, "wb").write(JPEG)
        return path

    def maker(self, online, frame=lambda v, p: None):
        return vdl_thumbs.Maker(self.store, os.path.join(self.tmp.name, "t"), download=self.download,
                                frame=frame, network_ok=lambda: online["ok"])

    def test_no_download_on_mobile_data_and_retried_on_wifi(self):
        online = {"ok": False}
        item = self.store.create_item("https://y/1", state=st.DONE, title="A", file_path=self.video,
                                      thumbnail_url="https://img/1.jpg")
        m = self.maker(online)
        m.want([self.store.get(item)])
        m.wait_idle()
        self.assertEqual(self.downloads, [])
        self.assertIsNone(self.store.get(item)["library_thumb"])     # not "no picture" for good
        online["ok"] = True                                          # later, on Wi-Fi
        m.want([self.store.get(item)])
        m.wait_idle()
        self.assertEqual(self.downloads, ["https://img/1.jpg"])
        self.assertTrue(vdl_thumbs.usable(self.store.get(item)["library_thumb"]))

    def test_local_picture_still_made_on_mobile_data(self):
        def frame(video, path):
            open(path, "wb").write(JPEG)
            return path
        item = self.store.create_item("https://y/2", state=st.DONE, title="B", file_path=self.video,
                                      thumbnail_url="https://img/2.jpg")
        m = self.maker({"ok": False}, frame=frame)
        m.want([self.store.get(item)])
        m.wait_idle()
        self.assertEqual(self.downloads, [])
        self.assertTrue(vdl_thumbs.usable(self.store.get(item)["library_thumb"]))


class Subtitles(unittest.TestCase):
    def test_no_network_on_mobile_data(self):
        with tempfile.TemporaryDirectory() as d:
            store = st.Store(os.path.join(d, "vdl.db"))
            video = os.path.join(d, "a.mp4")
            open(video, "wb").close()
            item = store.create_item("https://youtube.com/watch?v=a", state=st.DONE, title="A", file_path=video)
            calls, done = [], []
            f = vs.Fetcher(store, lambda: {"languages": ["en"], "auto_captions": True},
                           on_done=lambda i, saved, problem: done.append(problem),
                           extract=lambda url: calls.append(url) or {}, network_ok=lambda: False)
            f.request(item, None)
            f.request(item, [["en", "uploader", False]])
            f.wait_idle()
            self.assertEqual(calls, [])                              # nothing fetched
            self.assertEqual(done, [vs.Fetcher.WIFI_ONLY] * 2)
            store.close()


class SameRuleAsDownloads(unittest.TestCase):
    def test_netstate_rule(self):
        self.assertFalse(vdl_net.NetState(True, metered=True).allows(True))     # mobile data + Wi-Fi only
        self.assertTrue(vdl_net.NetState(True, metered=True).allows(False))
        self.assertTrue(vdl_net.NetState(True, metered=False).allows(True))


if __name__ == "__main__":
    unittest.main()
