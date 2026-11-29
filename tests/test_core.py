"""Offline unit tests (no network needed):  python -m unittest discover -s tests"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402


def fmt(fid, h=None, v="none", a="none", ext="mp4", tbr=100, proto="https"):
    return {"format_id": fid, "height": h, "vcodec": v, "acodec": a, "ext": ext,
            "tbr": tbr, "protocol": proto}


# A typical modern YouTube format list: no progressive files, separate streams only.
YOUTUBE = [
    fmt("140", ext="m4a", a="mp4a.40.2", tbr=130),
    fmt("140-drc", ext="m4a", a="mp4a.40.2", tbr=131),
    fmt("251", ext="webm", a="opus", tbr=150),
    fmt("134", 360, v="avc1.4d401e", tbr=300),
    fmt("136", 720, v="avc1.4d401f", tbr=1500),
    fmt("137", 1080, v="avc1.640028", tbr=4000),
    fmt("248", 1080, v="vp9", ext="webm", tbr=3000),
    fmt("313", 2160, v="vp9", ext="webm", tbr=12000),
    fmt("96", 1080, v="avc1", a="mp4a", proto="m3u8_native", tbr=5000),
]


class ExtractUrls(unittest.TestCase):
    def test_finds_links_in_messy_text(self):
        text = ("check this https://youtu.be/abc and (https://vimeo.com/123).\n"
                "dup https://youtu.be/abc\nnot a link: www.example.com")
        self.assertEqual(core.extract_urls(text), ["https://youtu.be/abc", "https://vimeo.com/123"])

    def test_empty(self):
        self.assertEqual(core.extract_urls(""), [])
        self.assertEqual(core.extract_urls(None), [])


class Humanize(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(core.human_size(0), "?")
        self.assertEqual(core.human_size(512), "512.0 B")
        self.assertEqual(core.human_size(5 * 1024 * 1024), "5.0 MB")

    def test_times(self):
        self.assertEqual(core.human_time(None), "?")
        self.assertEqual(core.human_time(42), "42s")
        self.assertEqual(core.human_time(125), "2m05s")
        self.assertEqual(core.human_time(3725), "1h02m")


class ChooseFormats(unittest.TestCase):
    def test_android_merges_best_h264_with_aac(self):
        self.assertEqual(core.choose_formats(YOUTUBE, "best", can_mux=True), ("mux", "137", "140"))

    def test_android_respects_height_limit(self):
        self.assertEqual(core.choose_formats(YOUTUBE, "720", can_mux=True), ("mux", "136", "140"))
        self.assertEqual(core.choose_formats(YOUTUBE, "480", can_mux=True), ("mux", "134", "140"))

    def test_audio_prefers_m4a_without_drc(self):
        self.assertEqual(core.choose_formats(YOUTUBE, "audio", can_mux=True), ("single", "140"))

    def test_without_mux_falls_back_to_single_file(self):
        self.assertEqual(core.choose_formats(YOUTUBE, "720", can_mux=False),
                         ("single", "best[height<=720]/best"))

    def test_progressive_used_when_it_is_as_good(self):
        formats = [fmt("18", 720, v="avc1", a="mp4a", tbr=900),
                   fmt("136", 720, v="avc1.4d401f"), fmt("140", ext="m4a", a="mp4a")]
        self.assertEqual(core.choose_formats(formats, "best", can_mux=True), ("single", "18"))

    def test_plain_video_site(self):
        formats = [fmt("hd", 1080, v="h264", a="aac"), fmt("sd", 480, v="h264", a="aac")]
        self.assertEqual(core.choose_formats(formats, "best", can_mux=True), ("single", "hd"))
        self.assertEqual(core.choose_formats(formats, "720", can_mux=False), ("single", "sd"))


class JobStatus(unittest.TestCase):
    def test_status_texts(self):
        job = core.Job(1, "https://x")
        self.assertEqual(job.status_text(), "Waiting...")
        job.status = core.WORKING
        self.assertIn("Getting video info", job.status_text())
        job.downloaded, job.total, job.percent, job.speed, job.eta = 50, 100, 50.0, 2048, 5
        self.assertIn("50%", job.status_text())
        job.status, job.error = core.FAILED, "boom"
        self.assertEqual(job.status_text(), "Failed: boom")


if __name__ == "__main__":
    unittest.main()
