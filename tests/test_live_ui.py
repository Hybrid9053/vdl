"""
v3.1 Live TV in the real desktop app (tests/live_app_check.py) and the player
hand-over (vdl_live_player.py).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import vdl_live  # noqa: E402
import vdl_live_player  # noqa: E402


def make_channel(**over):
    entry = {"id": "test-news", "name": "Test News", "stream": "https://streams.example.org/live.m3u8",
             "authorization": {"class": "A", "evidence": "https://example.org/terms", "checked": "2026-12-01"}}
    entry.update(over)
    channel, reason = vdl_live.check_channel(entry)
    assert channel is not None, reason
    return channel


class Player(unittest.TestCase):
    def test_android_extras_are_live(self):
        extras = vdl_live_player.live_extras(make_channel())
        self.assertEqual((extras["uri"], extras["live"], extras["key"], extras["title"]),
                         ("https://streams.example.org/live.m3u8", "1", "live:test-news", "Test News"))
        self.assertTrue(all(isinstance(v, str) for v in extras.values()))

    def test_desktop_player_choice(self):
        ch = make_channel()
        have = lambda *names: (lambda p: f"/usr/bin/{p}" if p in names else None)  # noqa: E731
        self.assertEqual(vdl_live_player.desktop_command(ch, have("vlc", "mpv"))[0], "/usr/bin/mpv")
        vlc = vdl_live_player.desktop_command(ch, have("vlc"))
        self.assertEqual((vlc[0], vlc[-1]), ("/usr/bin/vlc", ch.stream))
        self.assertIsNone(vdl_live_player.desktop_command(ch, have()))

    def test_reconnect_waits_like_android(self):
        r = vdl_live_player.Reconnect()
        self.assertEqual(vdl_live_player.RECONNECT_WAITS, (2, 4, 8, 15, 15, 15))
        self.assertEqual(r.lost(), 2)
        self.assertIs(r.lost(), False)                   # already counting down: no second timer
        r.reloading()
        self.assertEqual(r.lost(), 4)                    # that reload failed too
        r.reloading()
        r.playing()                                      # back: start again from the first wait
        self.assertEqual(r.lost(), 2)
        r = vdl_live_player.Reconnect(waits=(1, 1))
        for _ in range(2):
            r.lost()
            r.reloading()
        self.assertIsNone(r.lost())                      # gives up after the last wait

    def test_mpv_events(self):
        kind = vdl_live_player.mpv_event_kind
        self.assertEqual(kind({"event": "property-change", "name": "eof-reached", "data": True}), "lost")
        self.assertIsNone(kind({"event": "property-change", "name": "eof-reached", "data": False}))
        self.assertEqual(kind({"event": "end-file", "reason": "error"}), "lost")
        self.assertIsNone(kind({"event": "end-file", "reason": "stop"}))     # replaced by our reload
        self.assertIsNone(kind({"event": "end-file", "reason": "quit"}))
        self.assertEqual(kind({"event": "playback-restart"}), "playing")
        self.assertIsNone(kind({"request_id": 0, "error": "success"}))
        self.assertIsNone(kind("nonsense"))

    def test_mpv_is_started_with_its_keeper(self):
        if vdl_live_player.IS_ANDROID or os.name != "posix":
            self.skipTest("desktop (POSIX) only")
        started, keepers = [], []
        real_popen, real_thread = vdl_live_player.subprocess.Popen, vdl_live_player._keep_mpv
        vdl_live_player.subprocess.Popen = lambda cmd, **kw: started.append(cmd) or object()
        vdl_live_player._keep_mpv = lambda *a: keepers.append(a)
        try:
            ok, _ = vdl_live_player.play(make_channel(), which=lambda p: "/usr/bin/mpv" if p == "mpv" else None)
            ok_vlc, _ = vdl_live_player.play(make_channel(), which=lambda p: "/usr/bin/vlc" if p == "vlc" else None)
        finally:
            vdl_live_player.subprocess.Popen, vdl_live_player._keep_mpv = real_popen, real_thread
        self.assertTrue(ok and ok_vlc)
        mpv, vlc = started
        self.assertIn("--keep-open=yes", mpv)
        self.assertIn("--idle=yes", mpv)
        sock = next(a for a in mpv if a.startswith("--input-ipc-server="))[len("--input-ipc-server="):]
        self.assertEqual(oct(os.stat(os.path.dirname(sock)).st_mode & 0o777), "0o700")   # private
        self.assertEqual(mpv[-1], "https://streams.example.org/live.m3u8")
        self.assertFalse(any(a.startswith("--input-ipc-server") for a in vlc))           # VLC reconnects itself
        import shutil
        shutil.rmtree(os.path.dirname(sock), ignore_errors=True)

    def test_no_player_installed_says_what_to_do(self):
        ch = make_channel()
        real = vdl_live_player.desktop_command
        vdl_live_player.desktop_command = lambda c, which=None: None
        try:
            if vdl_live_player.IS_ANDROID:
                self.skipTest("desktop only")
            ok, problem = vdl_live_player.play(ch)
        finally:
            vdl_live_player.desktop_command = real
        self.assertFalse(ok)
        self.assertIn("VLC", problem)

    def test_refuses_a_non_https_stream(self):
        ch = make_channel()
        ch.stream = "http://streams.example.org/live.m3u8"   # (vdl_live never lets this through)
        self.assertEqual(vdl_live_player.play(ch)[0], False)


class LongNames(unittest.TestCase):
    def test_long_names_keep_their_beginning(self):
        # (seen on the Android emulator: "TEST Live stream (U...d Streaming demo)")
        import ast
        with open(os.path.join(os.path.dirname(HERE), "vdl_live_ui.py"), encoding="utf-8") as f:
            kv = next(n.value.value for n in ast.parse(f.read()).body
                      if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "KV")
        lines = kv.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == "shorten: True":
                self.assertEqual(lines[i + 1].strip(), "shorten_from: 'right'", f"KV line {i + 1}")


class AndroidLiveMode(unittest.TestCase):
    """The player screen's live mode (VdlPlayerActivity.java), checked in the source."""

    def setUp(self):
        with open(os.path.join(os.path.dirname(HERE), "android_res", "java", "org", "vdlapp", "vdl",
                               "VdlPlayerActivity.java"), encoding="utf-8") as f:
            self.src = f.read()

    def test_live_mode(self):
        self.assertIn('live = "1".equals(text(intent, "live"));', self.src)
        self.assertIn("if (live) start = 0;", self.src)                       # the live edge
        self.assertIn("MimeTypes.APPLICATION_M3U8", self.src)                  # HLS
        self.assertIn("ERROR_CODE_BEHIND_LIVE_WINDOW", self.src)               # recovers
        self.assertIn("if (live || key == null", self.src)                     # no hand-back file

    def test_network_drop_reconnects(self):
        src = self.src
        self.assertIn("RECONNECT_MS = {2000, 4000, 8000, 15000, 15000, 15000}", src)
        self.assertIn("if (live && canReconnect(e) && reconnects < RECONNECT_MS.length)", src)
        self.assertIn("ERROR_CODE_IO_NETWORK_CONNECTION_FAILED", src)
        self.assertIn("return httpStatus(e) >= 500;", src)                       # server errors retried
        self.assertIn("reconnects = 0;", src)                                    # back to normal once playing
        self.assertIn("handler.removeCallbacks(reconnect);               // never start playing in the background",
                      src)

    def test_live_messages(self):
        src = self.src
        self.assertIn("It may only play in some countries", src)                 # 401 / 403 / 451
        self.assertIn("stream address no longer works", src)                     # 404 / 410
        self.assertIn("insecure (http) address", src)                            # Android cleartext
        self.assertIn("damaged or isn't a video stream", src)                    # malformed playlist
        self.assertIn("VDL lost the connection to this channel", src)            # gave up reconnecting

    def test_hls_dependency(self):
        with open(os.path.join(os.path.dirname(HERE), "buildozer.spec"), encoding="utf-8") as f:
            self.assertIn("androidx.media3:media3-exoplayer-hls:1.11.1", f.read())


def run_check(*flags):
    with tempfile.TemporaryDirectory() as home:
        out = os.path.join(home, "live.json")
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                   KIVY_HOME=os.path.join(home, ".kivy"), TZ="UTC", KIVY_NO_ARGS="1")
        shots = os.environ.get("VDL_LIVE_SHOTS")
        cmd = [sys.executable, os.path.join(HERE, "live_app_check.py"), out] + ([shots] if shots else []) + list(flags)
        run = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
        data = json.load(open(out)) if os.path.exists(out) else {}
    return run.returncode, run.stdout + run.stderr, data


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class RealApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.log, cls.out = run_check()
        cls.steps = {s["name"]: s for s in cls.out.get("steps", [])}

    def test_ran_cleanly(self):
        self.assertEqual(self.code, 0, self.log[-4000:])
        self.assertNotIn("Traceback", self.log, self.log[-4000:])
        self.assertFalse(self.out.get("errors"))

    def test_live_tv_is_its_own_destination(self):
        self.assertEqual(self.steps["start"]["tab"], "collect")              # VDL still opens on Collect
        self.assertEqual(self.steps["start"]["side_nav"],
                         ["Collect", "Live TV", "Plan", "Activity", "Library", "Settings"])
        live = self.steps["live"]
        self.assertEqual((live["tab"], live["title"], live["page"]), ("live", "Live TV", "discover"))

    def test_only_authorized_channels_are_listed(self):
        rows = self.steps["live"]["rows"]
        self.assertEqual(rows, ["Habari Test", "Science Test", "Local Only Test"])
        self.assertNotIn("Not Authorized", rows)
        self.assertNotIn("YouTube Test", rows)
        self.assertEqual(self.steps["live"]["chips"], ["All", "News", "Science"])

    def test_search_and_categories(self):
        self.assertEqual(self.steps["search"]["found"], ["Science Test"])
        self.assertEqual(self.steps["search"]["rows"], [])
        self.assertIn("No channel matches", self.steps["search"]["message"])
        self.assertEqual(self.steps["category"]["science"], ["Science Test"])
        self.assertEqual(len(self.steps["category"]["rows"]), 3)               # tapped again: all

    def test_channel_sheet_follow_and_following(self):
        sheet = self.steps["sheet"]["sheet"]
        self.assertEqual((sheet["name"], sheet["can_watch"], sheet["follow"]), ("Habari Test", True, True))
        self.assertTrue(self.steps["follow"]["after"])
        self.assertEqual(self.steps["following"]["rows"], ["Habari Test"])

    def test_watch_and_latest(self):
        watch = self.steps["watch"]
        self.assertEqual(watch["played"], ["habari-test"])
        self.assertEqual(watch["checked"], ["https://streams.example.org/habari-test/live.m3u8"])  # checked first
        latest = self.steps["latest"]
        self.assertTrue(latest["sheet_closed_after_watch"])
        # watched (and also new): listed once, under Recently watched
        self.assertEqual(latest["sections"], ["RECENTLY WATCHED"])
        self.assertEqual(latest["rows"], ["Habari Test"])

    def test_broadcaster_region_limit_is_respected(self):
        region = self.steps["region"]
        self.assertFalse(region["can_watch"])
        self.assertFalse(region["played_more"])
        self.assertIn("ZZ", region["note"])

    def test_my_sources(self):
        self.assertIn("right to watch", self.steps["sources"]["message"])
        bad = self.steps["add_bad"]
        self.assertTrue(bad["still_open"])
        self.assertIn("404", bad["problem"])
        added = self.steps["added"]
        self.assertEqual((added["page"], added["source_title"], added["sheet_open"]),
                         ("source", "Home playlist", False))
        self.assertEqual(added["rows"], ["My News", "My Music"])               # rtmp entry skipped
        mine = self.steps["my_channel"]
        self.assertIn("Home playlist", mine["note"])
        self.assertEqual(len(mine["played"]), 3)                                # + catalogue one, + from the guide
        self.assertTrue(mine["played"][-1].startswith("my:"))
        self.assertEqual(self.steps["my_following"]["following"], ["My News", "Habari Test"])
        self.assertEqual(self.steps["my_following"]["rows"], ["My News", "Habari Test"])   # Latest
        removed = self.steps["removed"]
        self.assertEqual((removed["before"], removed["after"]), (["Home playlist"], []))
        self.assertEqual(removed["rows"], ["Habari Test"])                      # its follow went too

    def test_guide(self):
        none = self.steps["no_guide"]
        self.assertEqual((none["has_guide"], none["now_text"], none["next_text"], none["guide_button"]),
                         (False, "", "", 0))
        sheet = self.steps["guide_sheet"]
        self.assertTrue(sheet["has_guide"])
        self.assertIn("Morning Report", sheet["now_text"])
        self.assertTrue(sheet["now_text"].startswith("Now"))
        self.assertIn("Midday Music", sheet["next_text"])
        phone = self.steps["guide_sheet_phone"]
        self.assertTrue(phone["inside"], phone["buttons"])
        for text, width, needed in phone["buttons"]:
            self.assertGreaterEqual(width, needed, f"{text!r} is cut off on a phone")
        page = self.steps["guide_page"]
        self.assertEqual((page["page"], page["guide_title"], page["live_tab"], page["sheet_open"],
                          page["search_visible"]), ("guide", "My News", "sources", False, False))
        self.assertEqual([r[0] for r in page["guide_rows"]], ["Morning Report", "Midday Music", "Evening Debate"])
        self.assertEqual([r[1] for r in page["guide_rows"]], [True, False, False])
        self.assertIn("TIME ZONE", page["footer"][-1])
        back = self.steps["guide_back"]
        self.assertEqual((back["page"], back["rows"]), ("source", ["My News", "My Music"]))
        self.assertTrue(back["played"][-1].startswith("my:"))                    # Watch live on the guide

    def test_refused_stream_says_why(self):
        self.assertIn("Connecting to My Music", self.steps["refused_connecting"]["said"])
        refused = self.steps["refused"]
        self.assertIn("refused this stream", refused["sheet_problem"])          # in the sheet, in full
        self.assertEqual(refused["said"], "")                                   # not cut off in the status line
        self.assertTrue(refused["sheet_open"])                                  # the user stays on the channel
        self.assertFalse(refused["played_more"])

    def test_phone_layout_and_back(self):
        narrow = self.steps["narrow"]
        self.assertFalse(narrow["wide"])
        self.assertEqual(narrow["tab_buttons"], ["Collect", "Live TV", "Plan", "Activity", "Library"])
        self.assertEqual((narrow["tab"], narrow["page"]), ("live", "sources"))   # remembers its page
        self.assertTrue(self.steps["narrow_sources"]["tabs_fit"], "Live TV's own tabs fit a phone")
        self.assertEqual(self.out["back"], [True, "collect"])
        self.assertTrue(self.out["store_file"])


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class RealAppEmptyCatalogue(unittest.TestCase):
    """What users see when VDL's own list is empty."""

    @classmethod
    def setUpClass(cls):
        cls.code, cls.log, cls.out = run_check("--empty")
        cls.steps = {s["name"]: s for s in cls.out.get("steps", [])}

    def test_honest_empty_state(self):
        self.assertEqual(self.code, 0, self.log[-4000:])
        self.assertNotIn("Traceback", self.log)
        live = self.steps["live"]
        self.assertEqual((live["rows"], live["chips"]), ([], []))
        self.assertIn("No channels yet", live["message"])
        pages = self.steps["empty_pages"]["pages"]
        self.assertIn("follow appear here", pages["following"]["message"])
        self.assertIn("appear here", pages["latest"]["message"])
        self.assertEqual(self.steps["narrow"]["tab"], "live")


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class RealAppPublicChannels(unittest.TestCase):
    """Public channels (owner decision 2026-12-10): shown apart from the catalogue, labelled."""

    @classmethod
    def setUpClass(cls):
        cls.code, cls.log, cls.out = run_check("--public")
        cls.steps = {s["name"]: s for s in cls.out.get("steps", [])}

    def test_public_section_after_the_catalogue(self):
        self.assertEqual(self.code, 0, self.log[-4000:])
        self.assertNotIn("Traceback", self.log)
        public = self.steps["public"]
        # catalogue first, then the labelled public section; insecure and YouTube entries refused
        self.assertEqual(public["rows"], ["Habari Test", "Open News Test", "Open School Test"])
        self.assertEqual(public["sections"], ["PUBLIC CHANNELS - NOT VERIFIED BY VDL"])
        self.assertIn("pub-bad", self.log)
        self.assertIn("pub-yt", self.log)
        self.assertEqual(self.steps["live"]["chips"], ["All", "News", "Education"])

    def test_search_finds_public_channels(self):
        self.assertEqual(self.steps["public_search"]["found"], ["Open School Test"])

    def test_public_sheet_says_not_verified_and_plays(self):
        sheet = self.steps["public_sheet"]["sheet"]
        self.assertEqual(sheet["name"], "Open News Test")
        self.assertIn("Not verified by VDL", sheet["note"])
        self.assertTrue(sheet["can_watch"])
        watch = self.steps["public_watch"]
        self.assertEqual(watch["played"], ["pub-open-news"])
        self.assertEqual(watch["checked"], ["https://streams.example.org/pub-open-news/index.m3u8"])


if __name__ == "__main__":
    unittest.main()
