"""v3.0 Phase 3 group B: positions saved by the player (WP1, Java) and the audio screen (WP4). Offline.

The Java player can't run on the desktop, so its contract is checked in the source:
the emulator pass in docs/V3.0-PHASE-3-REPORT.md covers the behaviour.
"""

import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import vdl_player  # noqa: E402

JAVA = os.path.join(ROOT, "android_res", "java", "org", "vdlapp", "vdl", "VdlPlayerActivity.java")


def java():
    with open(JAVA, encoding="utf-8") as f:
        return f.read()


def method(src, signature):
    """The body of one Java method (by a unique piece of its signature)."""
    start = src.index(signature)
    i = src.index("{", start)
    depth, j, quote = 0, i, None
    while j < len(src):
        c = src[j]
        if quote:                                        # inside "..." or '...': braces don't count
            if c == "\\":
                j += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        else:
            depth += {"{": 1, "}": -1}.get(c, 0)
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError("unbalanced " + signature)


class ArtworkExtra(unittest.TestCase):
    def test_a_picture_that_exists(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
            ex = vdl_player.player_extras(3, "/d/song.mp3", artwork=f.name)
            self.assertEqual(ex["artwork"], f.name)

    def test_no_or_unusable_picture_is_empty(self):
        self.assertEqual(vdl_player.player_extras(3, "/d/song.mp3")["artwork"], "")
        self.assertEqual(vdl_player.player_extras(3, "/d/song.mp3", artwork="/gone.jpg")["artwork"], "")
        self.assertEqual(vdl_player.player_extras(3, "/d/song.mp3", artwork=None)["artwork"], "")
        with tempfile.TemporaryDirectory() as d:
            odd = os.path.join(d, "a\nb.jpg")
            open(odd, "wb").close()
            self.assertEqual(vdl_player.player_extras(3, "/d/song.mp3", artwork=odd)["artwork"], "")

    def test_still_plain_strings_and_old_extras_unchanged(self):
        ex = vdl_player.player_extras(7, "/d/a.mp4", title="A", start_ms=5)
        self.assertTrue(all(isinstance(v, str) for v in ex.values()))
        self.assertEqual(set(ex), {"uri", "key", "title", "start_ms", "subs", "sub_langs", "sub_labels",
                                   "lang", "subtitle", "share_uri", "artwork"})

    def test_library_sends_its_picture(self):
        os.environ.setdefault("KIVY_NO_ARGS", "1")
        try:
            import vdl_ctl_library
        except ImportError:
            self.skipTest("needs Kivy")
        with tempfile.NamedTemporaryFile(suffix=".jpg") as pic:
            pic.write(b"x" * 200)
            pic.flush()
            history = mock.Mock()
            history.get_playback.return_value = {"position_ms": 4000, "finished": False, "subtitle": ""}
            fake = types.SimpleNamespace(history=history, _subtitles_for=lambda item, target: [],
                                         _preferred_subtitle_language=lambda: "")
            item = {"id": 9, "title": "Song", "library_thumb": pic.name}
            with mock.patch.object(vdl_ctl_library.vdl_player, "play_in_vdl") as play:
                vdl_ctl_library.LibraryMixin._play_in_vdl(fake, item, "/d/song.mp3")
            self.assertEqual(play.call_args.kwargs["artwork"], pic.name)
            self.assertEqual(play.call_args.kwargs["start_ms"], 4000)
            item["library_thumb"] = "/gone.jpg"
            with mock.patch.object(vdl_ctl_library.vdl_player, "play_in_vdl") as play:
                vdl_ctl_library.LibraryMixin._play_in_vdl(fake, item, "/d/song.mp3")
            self.assertEqual(play.call_args.kwargs["artwork"], "")


class PositionsSavedByThePlayer(unittest.TestCase):
    """WP1 Java side."""

    def test_saved_when_the_screen_pauses(self):
        body = method(java(), "protected void onPause()")
        self.assertIn("super.onPause()", body)
        self.assertIn("saveHandBack()", body)
        # leaving (Back): paused first, so onStop has nothing new to write; multi-window: keeps playing
        self.assertIn("if (isFinishing()) player.pause();", body)
        self.assertEqual(body.count(".pause()"), 1)
        self.assertLess(body.index("player.pause()"), body.index("saveHandBack()"))

    def test_saved_when_playback_pauses_and_every_30_s(self):
        src = java()
        self.assertRegex(src, r"SAVE_EVERY_MS\s*=\s*30_?000")
        changed = method(src, "public void onIsPlayingChanged(boolean playing)")
        self.assertIn("saveHandBack()", changed)
        self.assertIn("removeCallbacks(periodicSave)", changed)
        self.assertIn("postDelayed(periodicSave, SAVE_EVERY_MS)", changed)
        run = method(src, "periodicSave = new Runnable()")
        self.assertIn("saveHandBack()", run)
        self.assertIn("postDelayed(this, SAVE_EVERY_MS)", run)
        self.assertIn("removeCallbacks(periodicSave)", method(src, "protected void onDestroy()"))

    def test_still_saved_when_leaving(self):
        body = method(java(), "protected void onStop()")
        self.assertIn("player.pause()", body)
        self.assertIn("saveHandBack()", body)

    def test_same_hand_back_is_not_written_twice(self):
        body = method(java(), "private void saveHandBack()")
        # nothing new = same duration/subtitle/error and under a second of position apart
        # (pause, then stop a moment later): seen on the emulator as two writes 78 ms apart
        self.assertIn("rest.equals(lastSaved) && Math.abs(position - lastPosition) < SAME_POSITION_MS", body)
        self.assertIn("lastSaved = rest", body)
        self.assertIn("lastPosition = position", body)
        self.assertRegex(java(), r"SAME_POSITION_MS\s*=\s*1000;")
        # still atomic: a temporary file renamed into place, same fields as 2.8.0
        self.assertIn(".json.tmp", body)
        self.assertIn("renameTo", body)
        for field in ("key", "position_ms", "duration_ms", "subtitle", "error"):
            self.assertIn('\\"%s\\":' % field, body)

    def test_position_file_is_on_disk_before_the_rename(self):
        # Audit L2: a flat battery right after a save must not leave an empty or lost file
        body = method(java(), "private void saveHandBack()")
        self.assertIn("out.getFD().sync()", body)
        self.assertLess(body.index("out.write("), body.index("out.getFD().sync()"))
        self.assertLess(body.index("out.getFD().sync()"), body.index("renameTo"))
        # a failed sync is only logged: the file is still renamed into place, as before
        self.assertIn('catch (IOException e) {\n                Log.w(TAG, "could not sync the position file", e);', body)

    def test_the_player_never_touches_the_database(self):
        self.assertNotRegex(java(), r"(?i)sqlite|history\.db")


class AudioScreen(unittest.TestCase):
    """WP4."""

    def test_title_and_artwork_go_in_the_media_metadata(self):
        src = java()
        self.assertIn("new MediaMetadata.Builder()", src)
        self.assertIn(".setTitle(", src)
        self.assertIn("setArtworkData(", src)
        self.assertIn("MediaMetadata.PICTURE_TYPE_FRONT_COVER", src)
        self.assertIn('text(intent, "artwork")', src)

    def test_audio_is_found_from_the_tracks(self):
        tracks = method(java(), "public void onTracksChanged(Tracks tracks)")
        self.assertIn("C.TRACK_TYPE_VIDEO", tracks)
        self.assertIn("showAsAudio()", tracks)

    def test_audio_screen_keeps_the_controls(self):
        body = method(java(), "private void showAsAudio()")
        for call in ("setControllerShowTimeoutMs(0)", "setControllerHideOnTouch(false)", "showController()",
                     "setFullscreenButtonClickListener(null)", '"exo_fullscreen"', "View.GONE",
                     "AUDIO_CONTENT_TYPE_MUSIC",
                     "getOverlayFrameLayout()"):
            with self.subTest(call=call):
                self.assertIn(call, body)

    def test_nothing_new_that_was_ruled_out(self):
        src = java()
        for word in ("MediaSession", "PictureInPicture", "Cast", "addMediaItem", "setMediaItems",
                     "startForegroundService"):
            with self.subTest(word=word):
                self.assertNotIn(word, src)

    def test_no_new_resources_or_dependencies(self):
        with open(os.path.join(ROOT, "buildozer.spec"), encoding="utf-8") as f:
            deps = next(line for line in f if line.startswith("android.gradle_dependencies"))
        self.assertEqual(re.findall(r"[\w.]+:[\w-]+:[\d.]+", deps),
                         ["androidx.media3:media3-exoplayer:1.11.1", "androidx.media3:media3-ui:1.11.1",
                          # v3.1: Live TV streams are HLS (same Media3 version, owner-approved Live TV)
                          "androidx.media3:media3-exoplayer-hls:1.11.1"])
        self.assertNotIn("R.layout", java())


if __name__ == "__main__":
    unittest.main()
