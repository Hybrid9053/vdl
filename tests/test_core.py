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


class MultiLanguageAudio(unittest.TestCase):
    """YouTube video with the original Swahili audio + an English auto-dub."""

    def formats(self):
        en = fmt("140", ext="m4a", a="mp4a.40.2", tbr=129.509)
        en["language_preference"] = -1
        sw = fmt("140", ext="m4a", a="mp4a.40.2", tbr=129.508)
        sw["language_preference"] = 10
        return [en, sw, fmt("136", 720, v="avc1.64001F")]

    def test_duplicate_ids_become_unique(self):
        ids = [f["format_id"] for f in core.make_format_ids_unique(self.formats())]
        self.assertEqual(ids, ["140-0", "140-1", "136"])

    def test_original_language_preferred_over_dub(self):
        formats = core.make_format_ids_unique(self.formats())
        self.assertEqual(core.choose_formats(formats, "best", can_mux=True), ("mux", "136", "140-1"))
        self.assertEqual(core.choose_formats(formats, "audio", can_mux=True), ("single", "140-1"))


class PortraitVideos(unittest.TestCase):
    def test_portrait_720p_counts_as_720p(self):
        tall = fmt("136", 1280, v="avc1.64001F")
        tall["width"] = 720
        small = fmt("135", 854, v="avc1.4D401F")
        small["width"] = 480
        formats = [tall, small, fmt("140", ext="m4a", a="mp4a.40.2")]
        self.assertEqual(core.choose_formats(formats, "720", can_mux=True), ("mux", "136", "140"))
        self.assertEqual(core.choose_formats(formats, "480", can_mux=True), ("mux", "135", "140"))


class FreeFileName(unittest.TestCase):
    def test_uses_next_free_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            final = os.path.join(d, "Video [id].mp4")
            open(final, "w").close()                               # name taken by a file
            ghost = os.path.join(d, "Video [id] (1).mp4")           # name taken invisibly

            def mux(v, a, out):
                if out == ghost:
                    raise OSError("open failed: EEXIST (File exists)")
                open(out, "w").close()
            got = core.merge_to_free_name("v", "a", final, mux=mux)
            self.assertEqual(got, os.path.join(d, "Video [id] (2).mp4"))

    def test_move_to_free_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as src_dir, tempfile.TemporaryDirectory() as dst:
            open(os.path.join(dst, "Video.mp4"), "w").close()         # name already taken
            src = os.path.join(src_dir, "Video.mp4")
            with open(src, "w") as fh:
                fh.write("data")
            got = core.move_to_free_name(src, dst)
            self.assertEqual(got, os.path.join(dst, "Video (1).mp4"))
            self.assertFalse(os.path.exists(src))
            self.assertEqual(open(got).read(), "data")

    def test_other_errors_are_raised(self):
        def mux(v, a, out):
            raise RuntimeError("no video track")
        with self.assertRaises(RuntimeError):
            core.merge_to_free_name("v", "a", "/nonexistent/x.mp4", mux=mux)


class Torrents(unittest.TestCase):
    MAGNET = "magnet:?xt=urn:btih:e75a1a6b922815d64cfa9b8904208d3a85143495&dn=debian&tr=udp://x:1/a"

    def test_detects_torrent_links(self):
        import vdl_torrent
        self.assertTrue(vdl_torrent.is_torrent_link(self.MAGNET))
        self.assertTrue(vdl_torrent.is_torrent_link("https://cdimage.debian.org/x/debian.iso.torrent"))
        self.assertFalse(vdl_torrent.is_torrent_link("https://youtu.be/abc"))

    def test_magnets_are_extracted_from_text(self):
        text = f"get this {self.MAGNET} and https://youtu.be/abc"
        self.assertEqual(core.extract_urls(text), [self.MAGNET, "https://youtu.be/abc"])

    def test_local_torrent_files(self):
        import vdl_torrent
        link = "file:///data/user/0/org.vdlapp.vdl/files/torrents/My%20File.torrent"
        self.assertTrue(vdl_torrent.is_torrent_link(link))
        self.assertEqual(vdl_torrent.local_torrent_path(link),
                         "/data/user/0/org.vdlapp.vdl/files/torrents/My File.torrent")
        self.assertIsNone(vdl_torrent.local_torrent_path(self.MAGNET))
        self.assertEqual(core.extract_urls(f"open {link} now"), [link])

    def test_output_path(self):
        import vdl_torrent
        st = {"dir": "/d", "bittorrent": {"info": {"name": "Movie"}}, "files": [{"path": "/d/Movie/a.mkv"}]}
        self.assertEqual(vdl_torrent.output_path(st), "/d/Movie")
        self.assertEqual(vdl_torrent.output_path({"dir": "/d", "files": [{"path": "/d/a.iso"}]}), "/d/a.iso")

    def test_torrent_job_status(self):
        job = core.Job(1, self.MAGNET)
        self.assertTrue(job.torrent)
        job.status, job.downloaded, job.total, job.percent, job.speed, job.peers = \
            core.WORKING, 50, 100, 50.0, 1024, 12
        self.assertIn("12 peers", job.status_text())


class Turbo(unittest.TestCase):
    def info(self, size, host="rr1---sn.googlevideo.com"):
        return {"formats": [{"format_id": "136", "url": f"https://{host}/videoplayback?id=1",
                             "filesize": size, "downloader_options": {"http_chunk_size": 1}}]}

    def test_splits_big_youtube_file_into_ranges(self):
        size = 12 * 1024 * 1024 + 5
        f = core.apply_turbo(self.info(size), chunk=4 * 1024 * 1024)["formats"][0]
        self.assertEqual(f["protocol"], "http_dash_segments")
        self.assertEqual(len(f["fragments"]), 4)
        self.assertTrue(f["fragments"][0]["url"].endswith("&range=0-4194303"))
        self.assertTrue(f["fragments"][-1]["url"].endswith(f"&range=12582912-{size - 1}"))
        self.assertNotIn("downloader_options", f)
        self.assertTrue(f["_vdl_turbo"])

    def test_leaves_small_or_other_sites_alone(self):
        small = core.apply_turbo(self.info(1000))["formats"][0]
        other = core.apply_turbo(self.info(50 * 1024 * 1024, host="cdn.example.com"))["formats"][0]
        self.assertNotIn("fragments", small)
        self.assertNotIn("fragments", other)


class PickApk(unittest.TestCase):
    ASSETS = [{"name": n, "browser_download_url": "u/" + n} for n in
              ("VDL-v2.1.0-all-devices.apk", "VDL-v2.1.0-arm64-v8a.apk",
               "VDL-v2.1.0-armeabi-v7a.apk", "VDL-v2.1.0-x86_64.apk")]

    def test_matching_cpu_type(self):
        self.assertEqual(core.pick_apk(self.ASSETS, "arm64-v8a"), "u/VDL-v2.1.0-arm64-v8a.apk")
        self.assertEqual(core.pick_apk(self.ASSETS, "armeabi-v7a"), "u/VDL-v2.1.0-armeabi-v7a.apk")

    def test_falls_back_to_universal(self):
        self.assertEqual(core.pick_apk(self.ASSETS, "mips"), "u/VDL-v2.1.0-all-devices.apk")
        self.assertEqual(core.pick_apk(self.ASSETS), "u/VDL-v2.1.0-all-devices.apk")

    def test_old_single_apk_release(self):
        self.assertEqual(core.pick_apk([{"name": "VDL-v2.0.1.apk", "browser_download_url": "x"}], "arm64-v8a"), "x")


class Robustness(unittest.TestCase):
    def test_unexpected_error_marks_job_failed_and_finishes(self):
        import tempfile
        finished = []
        with tempfile.TemporaryDirectory() as d:
            m = core.DownloadManager(d, archive=False, on_finish=finished.append)

            def boom(job):
                job.status = core.WORKING
                raise ValueError("kaboom")
            m._process = boom
            jobs = m.run(["https://example.com/v.mp4"])
        self.assertEqual(jobs[0].status, core.FAILED)
        self.assertIn("kaboom", jobs[0].error)
        self.assertEqual(len(finished), 1)


class AddWhileRunning(unittest.TestCase):
    def manager(self, d, delay):
        import time as _t
        m = core.DownloadManager(d, archive=False, jobs=2)

        def slow(job):
            job.status = core.WORKING
            _t.sleep(delay)
            job.status = core.DONE
        m._process = slow
        return m

    def test_links_added_during_a_batch_are_downloaded(self):
        import tempfile, threading, time as _t
        with tempfile.TemporaryDirectory() as d:
            m = self.manager(d, 0.4)
            th = threading.Thread(target=m.run, args=(["https://a.example/1.mp4"],))
            th.start()
            _t.sleep(0.1)
            self.assertTrue(m.add(["https://a.example/2.mp4", "https://a.example/3.mp4"]))
            th.join(10)
            self.assertFalse(th.is_alive())
            self.assertEqual([j.status for j in m.all_jobs], [core.DONE] * 3)
            self.assertEqual([j.idx for j in m.all_jobs], [1, 2, 3])

    def test_add_after_the_batch_finished_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            m = self.manager(d, 0)
            m.run(["https://a.example/1.mp4"])
            self.assertFalse(m.add(["https://a.example/2.mp4"]))

    def test_empty_batch_finishes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            m = self.manager(d, 0)
            self.assertEqual(m.run([]), [])


class CancelOneJob(unittest.TestCase):
    def test_cancelling_one_job_leaves_the_others_running(self):
        import tempfile, threading, time as _t
        with tempfile.TemporaryDirectory() as d:
            m = core.DownloadManager(d, archive=False, jobs=1)

            def slow(job):                      # simulates a download honouring cancel
                job.status = core.WORKING
                for _ in range(20):
                    if m._stopped(job):
                        job.status = core.CANCELLED
                        return
                    _t.sleep(0.02)
                job.status = core.DONE
            m._process = slow
            th = threading.Thread(target=m.run, args=(["https://a/1", "https://a/2", "https://a/3"],))
            th.start()
            _t.sleep(0.05)
            m.cancel_job(m.all_jobs[1])        # still queued
            th.join(10)
            self.assertEqual([j.status for j in m.all_jobs], [core.DONE, core.CANCELLED, core.DONE])


class AudioTimestamps(unittest.TestCase):
    def test_backwards_audio_times_are_nudged_forward(self):
        import android_muxer
        # the real sequence seen on Android: 377208163 then 377168458 (40 ms back)
        times, last, out = [377186830, 377208163, 377168458, 377189791, 377211124, 377232457], None, []
        for t in times:
            last = android_muxer.next_audio_time(t, last)
            out.append(last)
        self.assertEqual(out, sorted(out))                       # always increasing now
        self.assertEqual(len(set(out)), len(out))                # no duplicates
        self.assertEqual(out[-1], 377232457)                     # back in sync afterwards


class Duplicates(unittest.TestCase):
    def test_same_link_twice_is_downloaded_once(self):
        import tempfile, threading, time as _t
        with tempfile.TemporaryDirectory() as d:
            m = core.DownloadManager(d, archive=False, jobs=2)

            def slow(job):
                job.status = core.WORKING
                _t.sleep(0.3)
                job.status = core.DONE
            m._process = slow
            th = threading.Thread(target=m.run, args=(["https://a/same", "https://a/same", "https://a/other"],))
            th.start()
            _t.sleep(0.05)
            m.add(["https://a/same"])                    # e.g. shared again while running
            th.join(10)
            self.assertEqual([j.url for j in m.all_jobs], ["https://a/same", "https://a/other"])

    def test_link_can_be_downloaded_again_after_it_finished(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for _ in range(2):
                m = core.DownloadManager(d, archive=False)
                m._process = lambda job: setattr(job, "status", core.DONE)
                self.assertEqual(len(m.run(["https://a/again"])), 1)

    def test_duplicate_status_text(self):
        job = core.Job(1, "https://a/x")
        job.status, job.note = core.SKIPPED, "Already downloading in another card"
        self.assertEqual(job.status_text(), "Already downloading in another card")


class Playlists(unittest.TestCase):
    def test_playlist_hint(self):
        yes = ["https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/watch?v=a&list=PL1",
               "https://www.youtube.com/@channel", "https://www.youtube.com/@channel/videos",
               "https://soundcloud.com/u/sets/x"]
        no = ["https://www.tiktok.com/@user/video/7300000000", "https://www.instagram.com/@user/reel/1",
              "https://youtu.be/abc", "https://www.youtube.com/watch?v=abc"]
        for u in yes:
            self.assertTrue(core.PLAYLIST_HINT_RE.search(u), u)
        for u in no:
            self.assertFalse(core.PLAYLIST_HINT_RE.search(u), u)

    def test_playlists_off_does_not_expand(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            m = core.DownloadManager(d, archive=False, playlist=False)
            m._expand_playlist = lambda url: self.fail("must not expand when Playlists is OFF")
            m._process = lambda job: setattr(job, "status", core.DONE)
            self.assertEqual(len(m.run(["https://www.youtube.com/playlist?list=PL1"])), 1)


class CancelDoesNotRace(unittest.TestCase):
    def test_cancel_job_only_sets_the_flag(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            m = core.DownloadManager(d, archive=False)
            job = core.Job(1, "https://a/1")
            job.status = core.WORKING
            m.cancel_job(job)
            self.assertTrue(job.stop_requested)
            self.assertEqual(job.status, core.WORKING)     # the worker changes it, not the UI


class Storage(unittest.TestCase):
    def test_failed_merge_leaves_no_partial_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            final = os.path.join(d, "Video.mp4")

            def broken(v, a, out):
                with open(out, "w") as fh:
                    fh.write("half")
                raise RuntimeError("muxer would have stopped already")
            with self.assertRaises(RuntimeError):
                core.merge_to_free_name("v", "a", final, mux=broken)
            self.assertFalse(os.path.exists(final))

    def test_not_enough_space(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError) as ctx:
                core.check_free_space(d, 10 ** 15)               # 1 PB
            self.assertIn("not enough storage", str(ctx.exception))
            core.check_free_space(d, 1)                           # small: fine

    def test_prune_old_files(self):
        import tempfile, time as _t
        with tempfile.TemporaryDirectory() as d:
            old, new = os.path.join(d, "old.part"), os.path.join(d, "new.part")
            for p in (old, new):
                open(p, "w").close()
            os.utime(old, (_t.time() - 5 * 86400,) * 2)
            self.assertEqual(core.prune_old_files(d, max_age_days=3), 1)
            self.assertFalse(os.path.exists(old))
            self.assertTrue(os.path.exists(new))


class Aria2Security(unittest.TestCase):
    def test_secret_file_is_private(self):
        import stat, tempfile, vdl_torrent
        with tempfile.TemporaryDirectory() as d:
            a = vdl_torrent.Aria2("aria2c", d, d)
            path = a._write_conf()
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertIn(a.secret, open(path).read())


class Aria2Launch(unittest.TestCase):
    def test_hanging_launch_gives_up(self):
        import time as _t, vdl_torrent
        from unittest import mock

        def hang(*a, **k):
            _t.sleep(5)
        with mock.patch("subprocess.Popen", side_effect=hang):
            t0 = _t.time()
            with self.assertRaises(RuntimeError) as ctx:
                vdl_torrent._popen_with_timeout(["aria2c"], {}, None, 0.3)
            self.assertLess(_t.time() - t0, 2)
            self.assertIn("did not start in time", str(ctx.exception))

    def test_launch_error_is_reported(self):
        import vdl_torrent
        from unittest import mock
        with mock.patch("subprocess.Popen", side_effect=OSError("no such file")):
            with self.assertRaises(RuntimeError) as ctx:
                vdl_torrent._popen_with_timeout(["aria2c"], {}, None, 2)
            self.assertIn("no such file", str(ctx.exception))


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


class UpdateCheck(unittest.TestCase):
    def fake_release(self, tag, assets=None, **extra):
        import io
        import json
        from unittest import mock
        body = json.dumps({"tag_name": tag, "html_url": f"https://github.com/x/releases/tag/{tag}",
                           "assets": assets or [], **extra}).encode()

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return mock.patch("urllib.request.urlopen", return_value=Resp(body))

    def test_version_tuple(self):
        self.assertEqual(core.version_tuple("v2.10.1"), (2, 10, 1))
        self.assertGreater(core.version_tuple("v2.10.0"), core.version_tuple("2.9.9"))

    def test_newer_release_with_apk(self):
        assets = [{"name": "notes.txt", "browser_download_url": "u1"},
                  {"name": "VDL-v2.1.0.apk", "browser_download_url": "https://dl/VDL-v2.1.0.apk"}]
        with self.fake_release("v2.1.0", assets):
            info = core.check_for_update(current="2.0.0")
        self.assertEqual(info["version"], "2.1.0")
        self.assertEqual(info["apk_url"], "https://dl/VDL-v2.1.0.apk")

    def test_same_or_older_release_is_ignored(self):
        with self.fake_release("v2.0.0"):
            self.assertIsNone(core.check_for_update(current="2.0.0"))
        with self.fake_release("v1.9.0"):
            self.assertIsNone(core.check_for_update(current="2.0.0"))

    def test_prerelease_ignored(self):
        with self.fake_release("v3.0.0", prerelease=True):
            self.assertIsNone(core.check_for_update(current="2.0.0"))

    def test_offline_returns_none(self):
        from unittest import mock
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIsNone(core.check_for_update(current="2.0.0"))


if __name__ == "__main__":
    unittest.main()
