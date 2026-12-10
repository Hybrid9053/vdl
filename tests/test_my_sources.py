"""
Live TV > My Sources: playlist reading (vdl_m3u), adding / refreshing sources
over a real local web server (vdl_sources), and the store (vdl_live_store).
All playlists and addresses here are made up for the test.
"""

import http.server
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vdl_live_store  # noqa: E402
import vdl_m3u  # noqa: E402
import vdl_sources  # noqa: E402
from vdl_m3u import PlaylistError  # noqa: E402

GOOD = """#EXTM3U url-tvg="https://guide.example.org/epg.xml"
#EXTINF:-1 tvg-id="one.tz" tvg-name="One" tvg-logo="https://img.example.org/one.png" group-title="News" tvg-country="TZ" tvg-language="Swahili",Channel One
https://tv.example.org/one/index.m3u8
#EXTINF:-1 tvg-logo="http://img.example.org/two.png",Channel Two
#EXTGRP:Sport
#EXTVLCOPT:http-user-agent=Something
https://tv.example.org/two.m3u8
#EXTINF:-1,Bad scheme
rtmp://tv.example.org/live
#EXTINF:-1,Video site
https://www.youtube.com/watch?v=x
#EXTINF:-1,Local file
file:///etc/passwd
#EXTINF:-1,Again
https://tv.example.org/one/index.m3u8
"""

STREAM = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:7
#EXTINF:2.0,
seg7.ts
"""


class Parse(unittest.TestCase):
    def test_channel_list(self):
        p = vdl_m3u.parse(GOOD)
        self.assertEqual(p["kind"], "list")
        self.assertEqual([c["name"] for c in p["channels"]], ["Channel One", "Channel Two"])
        one, two = p["channels"]
        self.assertEqual((one["tvg_id"], one["group"], one["country"], one["language"], one["logo"]),
                         ("one.tz", "News", "TZ", "Swahili", "https://img.example.org/one.png"))
        self.assertEqual((two["group"], two["logo"]), ("Sport", ""))          # http logo dropped
        self.assertEqual(p["epg"], ["https://guide.example.org/epg.xml"])
        reasons = dict(p["skipped"])
        self.assertIn("only http", reasons["Bad scheme"])
        self.assertIn("YouTube", reasons["Video site"])
        self.assertIn("only http", reasons["Local file"])
        self.assertEqual(reasons["Again"], "listed twice")

    def test_windows_line_ends_bom_and_latin1(self):
        data = ("﻿" + GOOD.replace("\n", "\r\n")).encode("utf-8")
        self.assertEqual(len(vdl_m3u.parse(vdl_m3u.decode(data))["channels"]), 2)
        latin = '#EXTM3U\n#EXTINF:-1,Caf\xe9 TV\nhttps://tv.example.org/c.m3u8\n'.encode("latin-1")
        self.assertEqual(vdl_m3u.parse(vdl_m3u.decode(latin))["channels"][0]["name"], "Café TV")

    def test_bare_list_without_header(self):
        p = vdl_m3u.parse("https://tv.example.org/a.m3u8\nhttps://tv.example.org/b.m3u8\n")
        self.assertEqual([c["url"] for c in p["channels"]],
                         ["https://tv.example.org/a.m3u8", "https://tv.example.org/b.m3u8"])

    def test_single_stream(self):
        p = vdl_m3u.parse(STREAM, address="https://tv.example.org/live/stream.m3u8")
        self.assertEqual(p["kind"], "stream")
        self.assertEqual(p["channels"][0]["url"], "https://tv.example.org/live/stream.m3u8")
        with self.assertRaises(PlaylistError):
            vdl_m3u.parse(STREAM)                                          # a file: no address to play

    def test_single_stream_names(self):
        names = {"https://tv.example.org/live/.m3u8": "tv.example.org",
                 "https://demo.example.org/k8s/live/stable/live.isml/.m3u8": "demo.example.org",
                 "https://tv.example.org/hls/index.m3u8": "tv.example.org",
                 "https://tv.example.org/x/12345.m3u8": "tv.example.org",
                 "https://tv.example.org/news/habari-hd.m3u8": "habari-hd"}
        for address, name in names.items():
            self.assertEqual(vdl_m3u.parse(STREAM, address=address)["channels"][0]["name"], name, address)

    def test_malformed(self):
        for text in ("", "hello world", "<html><body>Not found</body></html>", "#EXTM3U\n",
                     "#EXTM3U\n#EXTINF:-1,Only bad\nudp://239.0.0.1:1234\n"):
            with self.subTest(text=text[:20]):
                with self.assertRaises(PlaylistError):
                    vdl_m3u.parse(text)
        with self.assertRaises(PlaylistError):
            vdl_m3u.decode(b"\x00\x01binary" * 10)
        with self.assertRaises(PlaylistError):
            vdl_m3u.decode(b"#" * (vdl_m3u.MAX_BYTES + 1))

    def test_too_many_entries(self):
        text = "#EXTM3U\n" + "".join(f"#EXTINF:-1,C{n}\nhttps://tv.example.org/{n}.m3u8\n"
                                     for n in range(vdl_m3u.MAX_ENTRIES + 3))
        p = vdl_m3u.parse(text)
        self.assertEqual(len(p["channels"]), vdl_m3u.MAX_ENTRIES)
        self.assertEqual(len(p["skipped"]), 3)

    def test_names_are_cleaned(self):
        p = vdl_m3u.parse("#EXTM3U\n#EXTINF:-1,Bad\x07name" + "x" * 500 + "\nhttps://tv.example.org/a\n")
        name = p["channels"][0]["name"]
        self.assertTrue(name.startswith("Badname"))
        self.assertLessEqual(len(name), vdl_m3u.MAX_TEXT)


class Server:
    """A local web server with made-up playlists (and failures)."""

    def __init__(self, files):
        self.files = files
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = outer.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if isinstance(body, int):
                    self.send_response(body)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Sources(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = vdl_live_store.LiveStore(self.dir.name)
        self.server = Server({"/list.m3u": GOOD.encode(), "/stream.m3u8": STREAM.encode(),
                              "/page.html": b"<html>nope</html>", "/secret.m3u": 403, "/broken.m3u": 500})

    def tearDown(self):
        self.server.close()
        self.store.close()
        self.dir.cleanup()

    def test_add_from_address_then_refresh(self):
        sid, playlist = vdl_sources.add(self.store, self.server.base + "/list.m3u", "My list")
        src = self.store.source(sid)
        self.assertEqual((src["name"], src["channels"], src["kind"], src["problem"]), ("My list", 2, "list", ""))
        self.assertEqual(src["epg"], ["https://guide.example.org/epg.xml"])
        before = [c["id"] for c in self.store.source_channels(sid)]
        self.store.set_following(before[0], True)
        self.server.files["/list.m3u"] = (GOOD + "#EXTINF:-1,Three\nhttps://tv.example.org/3.m3u8\n").encode()
        vdl_sources.refresh(self.store, sid)
        after = [c["id"] for c in self.store.source_channels(sid)]
        self.assertEqual(after[:2], before)                       # same addresses keep their ids
        self.assertEqual(len(after), 3)
        self.assertEqual(self.store.my_channel(before[0])["name"], "Channel One")

    def test_refresh_failure_keeps_the_channels(self):
        sid, _ = vdl_sources.add(self.store, self.server.base + "/list.m3u")
        self.server.files["/list.m3u"] = 500
        with self.assertRaises(PlaylistError):
            vdl_sources.refresh(self.store, sid)
        src = self.store.source(sid)
        self.assertEqual(src["channels"], 2)
        self.assertIn("HTTP 500", src["problem"])

    def test_single_stream_address(self):
        sid, playlist = vdl_sources.add(self.store, self.server.base + "/stream.m3u8")
        self.assertEqual(playlist["kind"], "stream")
        self.assertEqual(self.store.source_channels(sid)[0]["url"], self.server.base + "/stream.m3u8")
        sid, _ = vdl_sources.add(self.store, self.server.base + "/stream.m3u8", name="Kitchen TV")
        self.assertEqual(self.store.source_channels(sid)[0]["name"], "Kitchen TV")    # the given name
        vdl_sources.refresh(self.store, sid)
        self.assertEqual(self.store.source_channels(sid)[0]["name"], "Kitchen TV")    # kept on update

    def test_unavailable_and_wrong_addresses(self):
        cases = {"/missing.m3u": "404", "/secret.m3u": "refused", "/broken.m3u": "HTTP 500",
                 "/page.html": "not a channel list"}
        for path, words in cases.items():
            with self.subTest(path=path):
                with self.assertRaises(PlaylistError) as e:
                    vdl_sources.add(self.store, self.server.base + path)
                self.assertIn(words, str(e.exception))
        with self.assertRaises(PlaylistError) as e:
            vdl_sources.add(self.store, "http://127.0.0.1:9/none.m3u")       # nothing listens there
        self.assertIn("couldn't reach", str(e.exception))
        for bad in ("ftp://x.org/a.m3u", "javascript:alert(1)", "https://youtu.be/x", "not an address"):
            with self.assertRaises(PlaylistError):
                vdl_sources.add(self.store, bad)
        self.assertEqual(self.store.sources(), [])                           # nothing half-added

    def test_add_from_file(self):
        path = os.path.join(self.dir.name, "My channels.m3u")
        with open(path, "w", encoding="utf-8") as f:
            f.write(GOOD)
        sid, _ = vdl_sources.add(self.store, path, is_file=True)
        src = self.store.source(sid)
        self.assertEqual((src["name"], src["address"], src["channels"]), ("My channels", "", 2))
        with self.assertRaises(PlaylistError) as e:
            vdl_sources.refresh(self.store, sid)
        self.assertIn("from a file", str(e.exception))

    def test_remove_takes_its_follows_and_history(self):
        sid, _ = vdl_sources.add(self.store, self.server.base + "/list.m3u")
        other, _ = vdl_sources.add(self.store, self.server.base + "/stream.m3u8")
        mine = self.store.source_channels(sid)[0]["id"]
        keep = self.store.source_channels(other)[0]["id"]
        for cid in (mine, keep, "catalogue-channel"):
            self.store.set_following(cid, True)
            self.store.watched(cid)
        self.store.remove_source(sid)
        self.assertEqual(sorted(self.store.following()), sorted([keep, "catalogue-channel"]))
        self.assertEqual(sorted(self.store.recent()), sorted([keep, "catalogue-channel"]))
        self.assertIsNone(self.store.my_channel(mine))
        self.assertEqual([s["id"] for s in self.store.sources()], [other])


if __name__ == "__main__":
    unittest.main()


class StreamCheck(unittest.TestCase):
    """Before a computer's player opens a stream, VDL asks for it: failures get a clear message."""

    def setUp(self):
        import vdl_live_player
        self.check = vdl_live_player.check_stream
        self.server = Server({"/live.m3u8": STREAM.encode(), "/geo.m3u8": 403, "/legal.m3u8": 451,
                              "/gone.m3u8": 404, "/down.m3u8": 503, "/page": b"<!DOCTYPE html><html></html>",
                              "/seg.ts": b"\x47" + b"\x00" * 187})

    def tearDown(self):
        self.server.close()

    def test_answers(self):
        b = self.server.base
        self.assertEqual(self.check(b + "/live.m3u8"), "")
        self.assertEqual(self.check(b + "/seg.ts"), "")
        self.assertIn("only play in some countries", self.check(b + "/geo.m3u8"))
        self.assertIn("only play in some countries", self.check(b + "/legal.m3u8"))
        self.assertIn("no longer works", self.check(b + "/gone.m3u8"))
        self.assertIn("HTTP 503", self.check(b + "/down.m3u8"))
        self.assertIn("web page", self.check(b + "/page"))

    def test_unreachable_and_silent(self):
        import socket
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()                                        # nothing listens here
        self.assertIn("couldn't reach", self.check(f"http://127.0.0.1:{port}/live.m3u8"))
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)                                    # accepts, never answers
        try:
            self.assertIn("didn't answer",
                          self.check(f"http://127.0.0.1:{silent.getsockname()[1]}/x.m3u8", timeout=1))
        finally:
            silent.close()
