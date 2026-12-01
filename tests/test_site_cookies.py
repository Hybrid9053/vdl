"""Sites that set cookies while a video is read (TikTok: tt_chain_token...) refuse
the video file without them. VDL reads and downloads in separate yt-dlp sessions,
so the cookies must be carried over. Offline (yt-dlp sessions are faked)."""

import http.cookiejar
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402


def cookie(name, value="v", domain=".tiktok.com"):
    return http.cookiejar.Cookie(0, name, value, None, False, domain, True, True, "/", True, True,
                                 None, False, None, None, {})


class FakeYDL:
    """Records which cookies each download session had."""
    seen = []

    def __init__(self, opts):
        self.opts = opts
        self.cookiejar = http.cookiejar.CookieJar()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def process_ie_result(self, info, download=True):
        FakeYDL.seen.append(sorted(c.name for c in self.cookiejar))
        if FakeYDL.fail_first and len(FakeYDL.seen) == 1:
            raise core.yt_dlp.utils.DownloadError("HTTP Error 403: Forbidden")
        return {"requested_downloads": [{"filepath": "/tmp/x.mp4"}]}


class CarryCookies(unittest.TestCase):
    def setUp(self):
        FakeYDL.seen, FakeYDL.fail_first = [], False
        self.tmp = tempfile.TemporaryDirectory()
        self.mgr = core.DownloadManager(output_dir=self.tmp.name, use_aria2=False)
        self.job = core.Job(1, "https://vt.tiktok.com/abc/")
        self.job._site_cookies = [cookie("tt_chain_token"), cookie("ttwid")]

    def tearDown(self):
        self.tmp.cleanup()

    def test_download_session_gets_the_cookies(self):
        with mock.patch.object(core.yt_dlp, "YoutubeDL", FakeYDL), \
                mock.patch.object(core, "_checked_result", lambda r, verify=True: "/tmp/x.mp4"):
            self.mgr._run_format({}, {"formats": []}, "best", job=self.job)
        self.assertEqual(FakeYDL.seen, [["tt_chain_token", "ttwid"]])

    def test_fallback_session_gets_them_too(self):
        FakeYDL.fail_first = True
        info = {"formats": [{"format_id": "1", "_vdl_turbo": True}]}
        with mock.patch.object(core.yt_dlp, "YoutubeDL", FakeYDL), \
                mock.patch.object(core, "_checked_result", lambda r, verify=True: "/tmp/x.mp4"), \
                mock.patch.object(core, "apply_turbo", lambda i: None):
            self.mgr.turbo = True
            self.mgr._run_format({}, info, "best", job=self.job)
        self.assertEqual(FakeYDL.seen, [["tt_chain_token", "ttwid"]] * 2)

    def test_no_cookies_no_problem(self):
        y = FakeYDL({})
        core._give_cookies(y, core.Job(2, "https://x/"))
        core._give_cookies(y, None)
        self.assertEqual(list(y.cookiejar), [])


if __name__ == "__main__":
    unittest.main()
