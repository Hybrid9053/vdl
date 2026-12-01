"""v2.7.0 subtitles (vdl_subtitles): names, files, validation, source choice. Offline."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_subtitles as vs  # noqa: E402

SRT = "1\n00:00:01,000 --> 00:00:04,000\nHello\n\n2\n00:00:05,000 --> 00:00:08,000\nWorld\n"
VTT = "WEBVTT\n\n00:01.000 --> 00:04.000\nHello\n"
ASS = "[Script Info]\nScriptType: v4.00+\n\n[Events]\nFormat: Layer, Start, End, Style, Text\nDialogue: 0,0:00:01.00,0:00:04.00,Default,Habari\n"

YOUTUBE_LIKE = {   # uploader en + de, original ASR en-orig, machine translations sw/fr
    "subtitles": {"en": [{}], "de-DE": [{}], "live_chat": [{}]},
    "automatic_captions": {"en-orig": [{}], "en": [{}], "sw": [{}], "fr": [{}]},
}


class Names(unittest.TestCase):
    def test_languages(self):
        self.assertEqual([vs.base_language(c) for c in ("en-US", "en-orig", "SWA", "swahili", "", None)],
                         ["en", "en", "sw", "sw", "", ""])
        self.assertEqual(vs.language_name("sw"), "Swahili")
        self.assertEqual(vs.language_name("xx"), "XX")

    def test_labels_never_hide_machine_captions(self):
        self.assertEqual(vs.label("en", "uploader", site="YouTube"), "English (from YouTube)")
        self.assertEqual(vs.label("en", "auto"), "English (automatic captions)")
        self.assertEqual(vs.label("sw", "auto", translated=True), "Swahili (machine-translated)")
        self.assertEqual(vs.label("sw", "file"), "Swahili (file)")

    def test_sidecar_names_follow_the_video_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "Lecture 3 [abc].mp4")
            first = vs.sidecar_path(video, "en", "srt")
            self.assertEqual(os.path.basename(first), "Lecture 3 [abc].en.srt")
            open(first, "w").close()
            self.assertEqual(os.path.basename(vs.sidecar_path(video, "en", ".srt")), "Lecture 3 [abc].en.2.srt")
            self.assertEqual(os.path.basename(vs.sidecar_path(video, "en", "vtt", auto=True)),
                             "Lecture 3 [abc].en.auto.vtt")
            self.assertEqual(os.path.basename(vs.sidecar_path(video, "../x", "srt")), "Lecture 3 [abc].x.srt")

    def test_find_sidecars(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "Clip [a].mp4")
            for name in ("Clip [a].en.srt", "Clip [a].en.auto.vtt", "Clip [a].sw.2.ass", "Clip [a].srt",
                         "Clip [b].en.srt", "Clip [a].en.txt", "Clip [a].mp4"):
                open(os.path.join(d, name), "w").close()
            found = {os.path.basename(s["path"]): (s["language"], s["kind"]) for s in vs.find_sidecars(video)}
            self.assertEqual(found, {"Clip [a].en.srt": ("en", "file"), "Clip [a].en.auto.vtt": ("en", "auto"),
                                     "Clip [a].sw.2.ass": ("sw", "file"), "Clip [a].srt": (None, "file")})

    def test_language_from_file_name(self):
        self.assertEqual(vs.guess_language_from_name("Movie.sw.srt"), "sw")
        self.assertEqual(vs.guess_language_from_name("movie_english.srt"), "en")
        self.assertEqual(vs.guess_language_from_name("Film (Kiswahili).ass"), "sw")
        self.assertIsNone(vs.guess_language_from_name("movie.srt"))


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content, binary=False):
        path = os.path.join(self.d, name)
        with open(path, "wb" if binary else "w", encoding=None if binary else "utf-8") as fh:
            fh.write(content)
        return path

    def test_valid_files(self):
        self.assertEqual(vs.validate(self.write("a.srt", SRT)), (True, ""))
        self.assertEqual(vs.validate(self.write("a.vtt", VTT)), (True, ""))
        self.assertEqual(vs.validate(self.write("a.ass", ASS)), (True, ""))
        self.assertTrue(vs.validate(self.write("b.srt", ("﻿" + SRT).encode("utf-8"), binary=True))[0])
        self.assertTrue(vs.validate(self.write("c.srt", SRT.replace("Hello", "Café").encode("cp1252"), binary=True))[0])

    def test_invalid_files_are_refused_with_a_reason(self):
        cases = {"empty.srt": "", "notsrt.srt": "just some text", "notvtt.vtt": SRT,
                 "noevents.ass": "[Script Info]\n", "movie.txt": SRT}
        for name, content in cases.items():
            ok, reason = vs.validate(self.write(name, content))
            self.assertFalse(ok, name)
            self.assertTrue(reason, name)
        self.assertFalse(vs.validate(os.path.join(self.d, "missing.srt"))[0])
        with mock.patch.object(vs, "MAX_SIZE", 10):
            self.assertIn("too large", vs.validate(self.write("big.srt", SRT))[1])
        self.assertFalse(vs.validate(self.write("bin.srt", os.urandom(4000), binary=True))[0])

    def test_import_copies_next_to_the_video(self):
        video = self.write("Clip [a].mp4", "")
        picked = self.write("Downloads-film.sw.srt", SRT)
        dest = vs.import_file(picked, video)
        self.assertEqual(os.path.basename(dest), "Clip [a].sw.srt")
        self.assertTrue(os.path.exists(picked))                       # original left alone
        with self.assertRaises(ValueError):
            vs.import_file(self.write("bad.srt", "nope"), video)


class SourceChoice(unittest.TestCase):
    def test_tracks_are_split_into_uploader_automatic_and_translated(self):
        t = vs.source_tracks(YOUTUBE_LIKE)
        self.assertEqual(t["uploader"], {"en": "en", "de": "de-DE"})
        self.assertEqual(t["auto"], {"en": "en-orig"})
        self.assertEqual(sorted(t["translated"]), ["fr", "sw"])

    def test_without_any_evidence_several_languages_are_unsure(self):
        # (audit M4: these used to count as original captions and could be
        #  picked automatically although some are machine translations)
        t = vs.source_tracks({"automatic_captions": {"en": [{}], "sw": [{}]}})
        self.assertEqual(sorted(t["unsure"]), ["en", "sw"])
        self.assertEqual((t["auto"], t["translated"]), ({}, {}))
        self.assertEqual(vs.choose(t, ["en", "sw"]), [])                      # never automatic
        self.assertEqual(vs.label("sw", "auto", translated=None),
                         "Swahili (automatic captions, may be machine-translated)")

    def test_automatic_mode_prefers_uploader_then_original_captions_never_translations(self):
        t = vs.source_tracks(YOUTUBE_LIKE)
        self.assertEqual(vs.choose(t, ["en", "sw"]), [("en", "uploader")])
        t2 = vs.source_tracks({"automatic_captions": {"en-orig": [{}], "sw": [{}]}})
        self.assertEqual(vs.choose(t2, ["sw", "en"]), [("en-orig", "auto")])   # sw is a translation
        self.assertEqual(vs.choose(t2, ["en"], allow_auto=False), [])          # machine captions off
        self.assertEqual(vs.choose(vs.source_tracks({}), ["en"]), [])

    def test_preview_summary(self):
        self.assertEqual(vs.summary(vs.source_tracks(YOUTUBE_LIKE), ["en", "sw"]), "CC: English")
        t = vs.source_tracks({"automatic_captions": {"en-orig": [{}]}})
        self.assertEqual(vs.summary(t, ["en", "sw"]), "CC: English (automatic)")
        self.assertEqual(vs.summary(vs.source_tracks({}), ["en"]), "")

    def test_a_refused_download_is_explained_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "v.mp4")
            with mock.patch("yt_dlp.YoutubeDL") as ydl:
                ydl.return_value.__enter__.return_value.extract_info.side_effect = Exception(
                    "ERROR: Unable to download video subtitles for 'sw': HTTP Error 429: Too Many Requests")
                saved, problem = vs.fetch_source_subtitles("https://y/v", video, [("sw", "auto")])
            self.assertEqual(saved, [])
            self.assertIn("try again later", problem)
            self.assertEqual(vs.fetch_source_subtitles("https://y/v", video, []), ([], None))

    def test_no_provider_is_built_in(self):
        self.assertEqual(vs.PROVIDERS, [])
        self.assertEqual(vs.SubtitleProvider().search("/v.mp4"), [])



class FetcherTests(unittest.TestCase):
    def setUp(self):
        import vdl_store as st
        self.st = st
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.video = os.path.join(self.tmp.name, "Clip [a].mp4")
        open(self.video, "w").close()
        self.item = self.store.create_item("https://y/a", state=st.DONE, title="Clip", file_path=self.video)
        self.done = []
        self.prefs = {"languages": ["en", "sw"], "auto_captions": True}

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def fake_fetch(self, url, video, picks, ydl_opts=None, info=None):
        saved = []
        for code, kind in picks:
            path = vs.sidecar_path(video, vs.base_language(code), "srt", auto=kind == "auto")
            with open(path, "w") as fh:
                fh.write(SRT)
            saved.append({"path": path, "language": vs.base_language(code), "kind": kind, "format": "srt"})
        return saved, None

    def fetcher(self, info):
        return vs.Fetcher(self.store, lambda: self.prefs, on_done=lambda *a: self.done.append(a),
                          extract=lambda url: info)

    def test_automatic_mode_saves_and_records(self):
        with mock.patch.object(vs, "fetch_source_subtitles", self.fake_fetch):
            f = self.fetcher(YOUTUBE_LIKE)
            f.request(self.item)
            f.wait_idle()
        subs = self.store.item_subtitles(self.item)
        self.assertEqual([(s["language"], s["kind"], s["match"]) for s in subs], [("en", "uploader", "exact")])
        self.assertEqual(os.path.basename(subs[0]["path"]), "Clip [a].en.srt")
        self.assertEqual(len(self.done), 1)

    def test_machine_captions_can_be_switched_off(self):
        self.prefs["auto_captions"] = False
        with mock.patch.object(vs, "fetch_source_subtitles", self.fake_fetch):
            f = self.fetcher({"automatic_captions": {"en-orig": [{}]}})
            f.request(self.item)
            f.wait_idle()
        self.assertEqual(self.store.item_subtitles(self.item), [])

    def test_user_choice_with_a_translation_is_labelled(self):
        with mock.patch.object(vs, "fetch_source_subtitles", self.fake_fetch):
            f = self.fetcher(YOUTUBE_LIKE)
            f.request(self.item, picks=[["sw", "auto", True]])
            f.request(self.item, picks=[["sw", "auto", True]])         # again: nothing new
            f.wait_idle()
        subs = self.store.item_subtitles(self.item)
        self.assertEqual([(s["language"], s["kind"], s["match"]) for s in subs], [("sw", "auto", "translated")])
        listed = vs.subtitles_for_player(subs, self.video, site="YouTube")
        self.assertEqual([s["label"] for s in listed], ["Swahili (machine-translated)"])

    def test_missing_file_or_torrent_is_skipped(self):
        torrent = self.store.create_item("magnet:?xt=urn:btih:abc", state=self.st.DONE, file_path=self.video)
        os_missing = self.store.create_item("https://y/b", state=self.st.DONE, file_path="/nope.mp4")
        calls = []
        f = vs.Fetcher(self.store, lambda: self.prefs, extract=lambda url: calls.append(url) or {})
        f.request(torrent)
        f.request(os_missing)
        f.wait_idle()
        self.assertEqual(calls, [])

    def test_hand_placed_files_are_offered_too(self):
        placed = os.path.join(self.tmp.name, "Clip [a].sw.ass")
        with open(placed, "w") as fh:
            fh.write(ASS)
        listed = vs.subtitles_for_player([], self.video)
        self.assertEqual([(s["language"], s["label"]) for s in listed], [("sw", "Swahili (file)")])


if __name__ == "__main__":
    unittest.main()
