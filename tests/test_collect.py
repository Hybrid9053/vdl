"""Step 6 (Collect): size estimates, link previews and the Collector. Offline."""

import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_collect  # noqa: E402
import vdl_core as core  # noqa: E402
import vdl_sense  # noqa: E402
import vdl_store as st  # noqa: E402


def fmt(fid, h=None, v="none", a="none", ext="mp4", tbr=100, size=None, proto="https", w=None):
    return {"format_id": fid, "height": h, "width": w, "vcodec": v, "acodec": a, "ext": ext,
            "tbr": tbr, "filesize": size, "protocol": proto}


YT = [fmt("140", ext="m4a", a="mp4a.40.2", tbr=130, size=10_000_000),
      fmt("251", ext="webm", a="opus", tbr=150, size=11_000_000),
      fmt("18", 360, v="avc1", a="mp4a", tbr=500, size=40_000_000),
      fmt("136", 720, v="avc1.4d401f", tbr=1500, size=100_000_000),
      fmt("137", 1080, v="avc1.640028", tbr=4000, size=250_000_000),
      fmt("248", 1080, v="vp9", ext="webm", tbr=3000, size=200_000_000),
      fmt("313", 2160, v="vp9", ext="webm", tbr=12000, size=900_000_000)]


class Estimates(unittest.TestCase):
    def test_android_merges_h264_and_aac(self):
        self.assertEqual(vdl_sense.estimate(YT, "best", ffmpeg=None, can_mux=True), (260_000_000, 1080))
        self.assertEqual(vdl_sense.estimate(YT, "720", ffmpeg=None, can_mux=True), (110_000_000, 720))
        self.assertEqual(vdl_sense.estimate(YT, "audio", ffmpeg=None, can_mux=True), (10_000_000, None))

    def test_without_ffmpeg_or_merge_one_file(self):
        self.assertEqual(vdl_sense.estimate(YT, "best", ffmpeg=None, can_mux=False), (40_000_000, 360))

    def test_desktop_with_ffmpeg_any_codec(self):
        self.assertEqual(vdl_sense.estimate(YT, "best", ffmpeg="ffmpeg"), (911_000_000, 2160))
        self.assertEqual(vdl_sense.estimate(YT, "1080", ffmpeg="ffmpeg"), (261_000_000, 1080))

    def test_size_from_bitrate_when_unknown(self):
        f = [fmt("1", 720, v="avc1", a="mp4a", tbr=800)]
        self.assertEqual(vdl_sense._size(f[0], 100), 10_000_000)

    def test_quality_choices_skip_ones_that_change_nothing(self):
        keys = [q["key"] for q in vdl_sense.qualities(YT, ffmpeg=None, can_mux=True)]
        self.assertEqual(keys, ["best", "720", "480", "audio"])
        self.assertIn("audio", keys)
        self.assertNotIn("1080", keys)                 # = best (the video's top is 1080p)
        labels = {q["key"]: q["label"] for q in vdl_sense.qualities(YT, ffmpeg=None, can_mux=True)}
        self.assertEqual(labels["best"], "1080p")
        self.assertEqual(labels["480"], "360p")              # no 480p H.264 stream: honest label

    def test_single_file(self):
        q = vdl_sense.qualities([fmt("0", size=5000)])
        self.assertEqual(q, [{"key": "best", "label": "Original file", "size": 5000, "height": None}])


class Sense(unittest.TestCase):
    def test_torrent_needs_no_network(self):
        r = vdl_sense.probe("magnet:?xt=urn:btih:abc&dn=Big%20Show.iso")
        self.assertEqual((r["kind"], r["title"]), ("torrent", "Big Show.iso"))

    def test_site_names(self):
        self.assertEqual(core.site_name("Youtube", "https://youtu.be/x"), "YouTube")
        self.assertEqual(core.site_name("YoutubeTab", ""), "YouTube")
        self.assertEqual(core.site_name("generic", "https://www.example.org/a.mp4"), "example.org")
        self.assertEqual(core.site_name("Odysee", ""), "Odysee")

    def test_thumbnail_choice(self):
        info = {"thumbnails": [{"url": "https://t/a.webp", "width": 320},
                               {"url": "https://t/b.jpg", "width": 1280},
                               {"url": "https://t/c.jpg", "width": 336}]}
        self.assertEqual(vdl_sense.pick_thumbnail(info), "https://t/c.jpg")
        self.assertEqual(vdl_sense.pick_thumbnail({"thumbnail": "https://t/x.jpg"}), "https://t/x.jpg")

    def test_unreadable_link_gives_a_reason(self):
        with mock.patch.object(vdl_sense.yt_dlp, "YoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.extract_info.side_effect = Exception("ERROR: Video unavailable")
            r = vdl_sense.probe("https://example.com/v")
        self.assertEqual(r["error"], "Video unavailable")


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.results = {}
        self.changed = threading.Event()
        thumbs = os.path.join(self.tmp.name, "thumbs")
        self.collector = vdl_collect.Collector(self.store, thumbs, on_change=self.changed.set,
                                               probe=lambda url: self.results[url])
        self.no_thumbs = mock.patch.object(vdl_sense, "download_thumbnail", return_value=None)
        self.no_thumbs.start()

    def tearDown(self):
        self.no_thumbs.stop()
        self.store.close()
        self.tmp.cleanup()

    def wait_probed(self, n, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            items = self.store.pending()
            if len(items) >= n and all((i["meta"] or {}).get("probed") for i in items):
                return items
            time.sleep(0.02)
        self.fail("links were not read in time")

    def test_links_are_read_and_saved(self):
        self.results["https://y/1"] = {"kind": "video", "title": "Clip", "site": "YouTube", "extractor": "Youtube",
                                       "video_id": "1", "duration": 61, "uploader": "Me",
                                       "qualities": [{"key": "best", "label": "1080p", "size": 9, "height": 1080},
                                                     {"key": "audio", "label": "Audio only", "size": 1, "height": None}]}
        self.collector.start()
        self.assertEqual(self.collector.add(["https://y/1", "https://y/1?si=x"], quality="720"), (1, 1))
        item = self.wait_probed(1)[0]
        self.assertEqual((item["title"], item["site"], item["duration_s"], item["source_key"]),
                         ("Clip", "YouTube", 61, "Youtube:1"))
        self.assertEqual(item["quality"], "best")           # 720 isn't offered -> best
        self.assertEqual([q["key"] for q in item["meta"]["qualities"]], ["best", "audio"])

    def test_already_in_library(self):
        video = os.path.join(self.tmp.name, "clip.mp4")
        open(video, "wb").close()
        done = self.store.create_item("https://youtu.be/1", state=st.DONE, source_key="Youtube:1", file_path=video)
        self.results["https://y/1"] = {"kind": "video", "extractor": "Youtube", "video_id": "1", "qualities": []}
        self.collector.start()
        self.collector.add(["https://y/1"])
        item = self.wait_probed(1)[0]
        self.assertEqual(item["meta"]["duplicate"], {"id": done, "file_path": video})

    def test_playlist_becomes_one_item_per_video(self):
        self.results["https://y/list"] = {"kind": "playlist", "title": "Course", "site": "YouTube",
                                          "entries": [{"url": f"https://y/{n}", "title": f"Part {n}", "duration": 60}
                                                      for n in range(3)]}
        self.collector.start()
        self.collector.add(["https://y/list"], quality="480")
        items = self.wait_probed(3)
        self.assertEqual([i["title"] for i in items], ["Part 0", "Part 1", "Part 2"])
        self.assertEqual({i["quality"] for i in items}, {"480"})
        self.assertIsNone(self.store.find_pending("https://y/list"))
        self.assertEqual(items[0]["meta"]["playlist"], "Course")

    def test_error_is_kept_and_can_be_retried(self):
        self.results["https://y/1"] = {"kind": "video", "error": "Video unavailable"}
        self.collector.start()
        self.collector.add(["https://y/1"])
        item = self.wait_probed(1)[0]
        self.assertEqual(item["meta"]["error"], "Video unavailable")
        self.results["https://y/1"] = {"kind": "video", "title": "Back", "qualities": []}
        self.collector.retry(item["id"])
        time.sleep(0.2)
        item = self.wait_probed(1)[0]
        self.assertEqual((item["title"], item["meta"]["error"]), ("Back", None))

    def test_unread_links_are_read_after_a_restart(self):
        item_id = self.store.create_item("https://y/9", state=st.PENDING, meta={"probed": False})
        self.results["https://y/9"] = {"kind": "video", "title": "Later", "qualities": []}
        self.collector.start()
        self.assertEqual(self.wait_probed(1)[0]["id"], item_id)

    def test_remove_and_quality(self):
        self.results["https://y/1"] = {"kind": "video", "qualities": []}
        self.collector.start()
        self.collector.add(["https://y/1"])
        item = self.wait_probed(1)[0]
        self.collector.set_quality(item["id"], "audio")
        self.assertEqual(self.store.get(item["id"])["quality"], "audio")
        self.collector.set_quality(item["id"], "8k")                      # unknown: ignored
        self.assertEqual(self.store.get(item["id"])["quality"], "audio")
        self.collector.remove(item["id"])
        self.assertEqual(self.store.pending(), [])

    def test_get_hands_the_item_to_the_engine(self):
        self.results["https://y/1"] = {"kind": "video", "qualities": []}
        self.collector.start()
        self.collector.add(["https://y/1"], quality="audio")
        item = self.wait_probed(1)[0]
        seen = []
        m = core.DownloadManager(self.tmp.name, archive=False, store=self.store)
        m._process = lambda job: (seen.append(job.quality), setattr(job, "status", core.DONE))
        jobs = m.run(self.collector.ready())
        self.assertEqual((jobs[0].item_id, seen), (item["id"], ["audio"]))
        self.assertEqual(self.store.pending(), [])
        self.assertIn((st.PENDING, st.QUEUED, "started from Collect"),
                      [(e["from_state"], e["to_state"], e["detail"]) for e in self.store.events(item["id"])])

    def test_get_from_collect_downloads_even_if_downloaded_before(self):
        item_id = self.store.create_item("https://y/1", state=st.PENDING, meta={"probed": True})
        forced = []
        m = core.DownloadManager(self.tmp.name, archive=True, store=self.store)
        m._process = lambda job: (forced.append(job.force), setattr(job, "status", core.DONE))
        m.run([self.store.get(item_id)])
        m2 = core.DownloadManager(self.tmp.name, archive=True, store=self.store)
        m2._process = lambda job: (forced.append(job.force), setattr(job, "status", core.DONE))
        m2.run(["https://y/2"])
        self.assertEqual(forced, [True, False])               # a plain link keeps the archive check

    def test_pending_links_are_not_library_or_activity(self):
        self.store.create_item("https://y/1", state=st.PENDING)
        self.assertEqual(self.store.library(), [])
        self.assertEqual(self.store.recover(), [])


if __name__ == "__main__":
    unittest.main()
