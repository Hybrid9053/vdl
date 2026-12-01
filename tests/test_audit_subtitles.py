"""
v2.7.0 audit M3 + M4: subtitle language from file names, and which automatic
captions are originals vs machine translations. Offline.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_store as st  # noqa: E402
import vdl_subtitles as vs  # noqa: E402


class FileNameLanguage(unittest.TestCase):
    def test_sure_only_with_exactly_one_reliable_language(self):
        sure = {"Movie.en.hi.srt": "en",            # English for the hard of hearing - not Hindi
                "Movie.EN.SDH.srt": "en", "Movie.fr.forced.srt": "fr", "Movie.eng.srt": "en",
                "movie_english.srt": "en", "Film (Kiswahili).ass": "sw", "Movie.sw.srt": "sw",
                "Movie_pt-BR.srt": "pt", "Clip [abc].en.vtt": "en"}
        for name, code in sure.items():
            self.assertEqual(vs.language_from_name(name), (code, True), name)

    def test_ambiguous_words_are_only_suggestions(self):
        unsure = {"Movie.hi.srt": "hi", "Show.S01E01.it.srt": "it", "Movie.2019.so.srt": "so",
                  "Interview.id.srt": "id", "It.Follows.2014.srt": "it",
                  "Movie.en.sw.srt": "sw",            # two languages: ask
                  "So.Long.en.srt": "en"}             # a reliable word next to an ambiguous one: ask
        for name, code in unsure.items():
            self.assertEqual(vs.language_from_name(name), (code, False), name)
            self.assertIsNone(vs.guess_language_from_name(name), name)

    def test_no_language(self):
        for name in ("movie.srt", "Talk [ab12].srt", "Episode 01.srt"):
            self.assertEqual(vs.language_from_name(name), (None, False), name)

    def test_import_without_a_sure_language_is_undetermined(self):
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "Clip [a].mp4")
            open(video, "wb").close()
            picked = os.path.join(d, "Movie.it.srt")
            with open(picked, "w") as fh:
                fh.write("1\n00:00:01,000 --> 00:00:02,000\nCiao\n")
            dest = vs.import_file(picked, video)            # (the app asks first; never guesses)
            self.assertEqual(os.path.basename(dest), "Clip [a].und.srt")


class CaptionEvidence(unittest.TestCase):
    def test_orig_marker(self):
        t = vs.source_tracks({"language": "en", "automatic_captions": {"en-orig": [], "en": [], "sw": [], "fr": []}})
        self.assertEqual((t["auto"], sorted(t["translated"]), t["unsure"]), ({"en": "en-orig"}, ["fr", "sw"], {}))
        self.assertEqual(vs.choose(t, ["en", "sw"]), [("en-orig", "auto")])

    def test_video_language_when_no_marker(self):
        t = vs.source_tracks({"language": "sw", "automatic_captions": {"en": [], "sw": [], "fr": []}})
        self.assertEqual((t["auto"], sorted(t["translated"])), ({"sw": "sw"}, ["en", "fr"]))
        self.assertEqual(vs.choose(t, ["en", "sw"]), [("sw", "auto")])     # English (a translation) never

    def test_video_language_without_a_matching_track_is_no_evidence(self):
        t = vs.source_tracks({"language": "de", "automatic_captions": {"en": [], "sw": []}})
        self.assertEqual(sorted(t["unsure"]), ["en", "sw"])

    def test_single_track_is_the_original(self):
        t = vs.source_tracks({"automatic_captions": {"sw": []}})
        self.assertEqual((t["auto"], t["unsure"]), ({"sw": "sw"}, {}))

    def test_unsure_pick_is_stored_and_labelled_honestly(self):
        with tempfile.TemporaryDirectory() as d:
            store = st.Store(os.path.join(d, "vdl.db"))
            video = os.path.join(d, "Clip [a].mp4")
            open(video, "wb").close()
            item = store.create_item("https://y/a", state=st.DONE, title="Clip", file_path=video)
            info = {"automatic_captions": {"en": [], "sw": []}}

            def fake_fetch(url, video_path, picks, ydl_opts=None, info=None):
                path = vs.sidecar_path(video_path, "sw", "vtt", auto=True)
                with open(path, "w") as fh:
                    fh.write("WEBVTT\n\n00:01.000 --> 00:02.000\nHabari\n")
                return [{"path": path, "language": "sw", "kind": "auto", "format": "vtt"}], None
            original = vs.fetch_source_subtitles
            vs.fetch_source_subtitles = fake_fetch
            try:
                f = vs.Fetcher(store, lambda: {"languages": ["sw"], "auto_captions": True},
                               extract=lambda url: info)
                f.request(item, [["sw", "auto", None]])               # the user picked an unsure track
                f.wait_idle()
            finally:
                vs.fetch_source_subtitles = original
            rows = store.item_subtitles(item)
            self.assertEqual(rows[0]["match"], "unsure")
            labels = [s["label"] for s in vs.subtitles_for_player(rows, video)]
            self.assertEqual(labels, ["Swahili (automatic captions, may be machine-translated)"])
            store.close()


if __name__ == "__main__":
    unittest.main()
