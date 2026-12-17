"""
Live TV catalogue rules (vdl_live.py) and the user's Live TV data (vdl_live_store.py).
Test channels below are made up and exist only in this file - they are never
shipped (VDL's own list, vdl_live_channels.py, holds only owner-approved channels).
"""

import datetime
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vdl_live  # noqa: E402
import vdl_live_store  # noqa: E402


def entry(**over):
    e = {"id": "test-news", "name": "Test News", "country": "TZ", "languages": ["Swahili", "English"],
         "categories": ["News"], "stream": "https://streams.example.org/news/live.m3u8",
         "website": "https://news.example.org", "logo": "https://news.example.org/logo.png",
         "description": "Made-up channel for tests", "regions": [], "added": "2026-12-01",
         "authorization": {"class": "A", "evidence": "https://news.example.org/terms", "checked": "2026-12-01"}}
    e.update(over)
    return e


class ChannelRules(unittest.TestCase):
    def ok(self, **over):
        channel, reason = vdl_live.check_channel(entry(**over))
        self.assertIsNotNone(channel, reason)
        return channel

    def refused(self, **over):
        channel, reason = vdl_live.check_channel(entry(**over))
        self.assertIsNone(channel)
        return reason

    def test_authorized_channel_is_listed(self):
        c = self.ok()
        self.assertEqual((c.id, c.name, c.languages, c.categories), ("test-news", "Test News",
                                                                     ["Swahili", "English"], ["News"]))

    def test_only_class_a_plays(self):
        for cls in ("B", "C", "D", "E", "", None, "a"):
            with self.subTest(cls=cls):
                self.refused(authorization={"class": cls, "evidence": "https://x.org/t", "checked": "2026-12-01"})
        self.refused(authorization=None)

    def test_evidence_and_date_required(self):
        self.refused(authorization={"class": "A", "checked": "2026-12-01"})
        self.refused(authorization={"class": "A", "evidence": "http://x.org/t", "checked": "2026-12-01"})
        self.refused(authorization={"class": "A", "evidence": "https://x.org/t"})
        self.refused(authorization={"class": "A", "evidence": "https://x.org/t", "checked": "1 Dec"})

    def test_youtube_is_never_allowed(self):
        for field, url in (("stream", "https://www.youtube.com/watch?v=abc"),
                           ("stream", "https://youtu.be/abc"),
                           ("stream", "https://rr3---sn.googlevideo.com/videoplayback"),
                           ("website", "https://m.youtube.com/@channel/live"),
                           ("logo", "https://i.ytimg.com/vi/x/hq.jpg")):
            with self.subTest(url=url):
                self.assertIn("YouTube", self.refused(**{field: url}))
        self.assertIn("YouTube", self.refused(authorization={
            "class": "A", "evidence": "https://www.youtube.com/about", "checked": "2026-12-01"}))
        self.ok(website="https://notyoutube.com.example.org")      # only real YouTube hosts

    def test_https_only(self):
        self.refused(stream="http://streams.example.org/live.m3u8")
        self.refused(stream="rtmp://streams.example.org/live")
        self.refused(stream="")
        self.refused(website="http://news.example.org")

    def test_bad_fields(self):
        self.refused(id="Bad Id")
        self.refused(name="  ")
        self.refused(languages="Swahili")
        self.refused(categories=["News", 3])
        self.refused(regions=["tz"])
        self.refused(added="yesterday")

    def test_regions(self):
        everywhere = self.ok()
        self.assertTrue(everywhere.plays_in("US") and everywhere.plays_in(""))
        local = self.ok(regions=["TZ", "KE"])
        self.assertTrue(local.plays_in("tz"))
        self.assertFalse(local.plays_in("US"))
        self.assertFalse(local.plays_in(""))                   # unknown country: not promised

    def test_search_and_new(self):
        c = self.ok()
        self.assertTrue(c.matches("swahili news"))
        self.assertFalse(c.matches("sport"))
        self.assertTrue(c.is_new(datetime.date(2026, 12, 10)))
        self.assertFalse(c.is_new(datetime.date(2027, 2, 1)))


class CatalogueRules(unittest.TestCase):
    def test_refused_entries_never_show(self):
        cat = vdl_live.Catalogue({"schema": 1, "channels": [
            entry(), entry(id="b-channel", authorization={"class": "B"}),
            entry(id="yt", stream="https://youtu.be/x"), entry(), "junk"]})
        self.assertEqual([c.id for c in cat.channels], ["test-news"])
        self.assertEqual(sorted(str(r[0]) for r in cat.refused), ["4", "b-channel", "test-news", "yt"])

    def test_unknown_schema_lists_nothing(self):
        self.assertEqual(len(vdl_live.Catalogue({"schema": 99, "channels": [entry()]})), 0)

    def test_find_and_categories(self):
        cat = vdl_live.Catalogue({"channels": [
            entry(), entry(id="sport-one", name="Sport One", categories=["Sport"], languages=["English"],
                           added="2026-01-01")]})
        self.assertEqual(cat.categories(), ["News", "Sport"])
        self.assertEqual([c.id for c in cat.find(category="Sport")], ["sport-one"])
        self.assertEqual([c.id for c in cat.find("swahili")], ["test-news"])
        self.assertEqual([c.id for c in cat.new_channels(datetime.date(2026, 12, 10))], ["test-news"])
        self.assertIs(cat.get("sport-one"), cat.channels[1])
        self.assertIsNone(cat.get("nope"))

    def test_shipped_catalogue_is_valid_and_honest(self):
        import vdl_live_channels
        cat = vdl_live.load_bundled()
        self.assertEqual(cat.refused, [], "every shipped channel must pass the rules")
        self.assertEqual(len(cat), len(vdl_live_channels.CATALOGUE["channels"]))

    def test_shipped_dc_channels(self):
        """The first authorized channels (owner decision 2026-12-10): DC government, CC BY 3.0."""
        cat = vdl_live.load_bundled()
        dc = [c for c in cat.channels if c.id.startswith("dc-")]
        self.assertEqual([c.id for c in dc], ["dc-dcn", "dc-dcc", "dc-dkn"])
        for c in dc:
            self.assertTrue(c.stream.startswith("https://video.oct.dc.gov/out/u/"), c.stream)
            self.assertEqual(c.evidence, "https://entertainment.dc.gov/page/terms-and-conditions-use")
            self.assertIn("Creative Commons Attribution 3.0", c.description)   # the licence needs credit
            self.assertIn("OCTFME", c.description)
            self.assertEqual(c.regions, ())


class PublicChannels(unittest.TestCase):
    """Public channels: not authorized, kept apart, still https and never YouTube."""

    def entry(self, **kw):
        e = {"id": "pub-open-news", "name": "Open News", "country": "KE", "languages": ["English"],
             "categories": ["News"], "stream": "https://example.org/live.m3u8", "website": "https://example.org",
             "iptv_org_id": "OpenNews.ke"}
        e.update(kw)
        return e

    def test_checks(self):
        ok, why = vdl_live.check_public(self.entry())
        self.assertIsNone(why)
        self.assertTrue(ok.public)
        self.assertFalse(ok.mine)
        for bad, reason in ((dict(stream="http://example.org/a.m3u8"), "stream is not https"),
                            (dict(stream="https://www.youtube.com/watch?v=x"), "YouTube is not allowed in Live TV"),
                            (dict(website="https://youtu.be/x"), "YouTube is not allowed in Live TV"),
                            (dict(id="open-news"), "bad id"),
                            (dict(name=" "), "no name"),
                            (dict(logo="http://example.org/l.png"), "website or logo is not https")):
            self.assertEqual(vdl_live.check_public(self.entry(**bad)), (None, reason), bad)

    def test_public_is_not_the_catalogue(self):
        # a public entry has no evidence, so the authorized catalogue refuses it
        self.assertEqual(vdl_live.check_channel(self.entry())[1], "not authorized for playback in VDL (class A)")

    def test_blocked_channels_are_dropped(self):
        data = {"channels": [self.entry(), self.entry(id="pub-other", name="Other", iptv_org_id="Other.ke")]}
        lst = vdl_live.PublicChannels(data, blocked={"Other.ke"})
        self.assertEqual([c.id for c in lst.channels], ["pub-open-news"])
        self.assertEqual(lst.refused, [("pub-other", "blocked at the copyright holder's request")])

    def test_shipped_public_list(self):
        import vdl_public_channels
        lst = vdl_live.load_public(enabled=True)
        self.assertEqual(lst.refused, [])
        self.assertEqual(len(lst), len(vdl_public_channels.PUBLIC["channels"]))
        self.assertGreaterEqual(len(lst), 50)
        catalogue = {c.id for c in vdl_live.load_bundled().channels}
        streams = {c.stream for c in vdl_live.load_bundled().channels}
        for c in lst.channels:
            self.assertNotIn(c.id, catalogue)
            self.assertNotIn(c.stream, streams)             # an authorized channel is never listed twice
            self.assertIn(".m3u8", c.stream.lower())        # HLS, as the Android live player expects
        # broadcasters whose terms explicitly forbid apps are never in the list
        text = " ".join(c.stream + " " + c.name for c in lst.channels).lower()
        for word in ("aljazeera", "getaj.net", "france24", "cgtn", "bloomberg", "bbc", "arte"):
            self.assertNotIn(word, text)
        # the owner-picked free sports / motorsport / fighting / nature channels (2026-12-10)
        for cat in ("Sports", "Motorsport", "Fighting", "Animals & Nature"):
            self.assertTrue(lst.find(category=cat), cat)
        self.assertNotIn("smartplaytv", text)               # re-sellers are never the source

    def test_public_channels_are_on_in_this_release(self):
        # owner decision 2026-12-17 (3.1.0): shown, labelled "not verified by VDL"
        import vdl_public_channels
        self.assertTrue(vdl_live.PUBLIC_CHANNELS_ON)
        shipped = len(vdl_public_channels.PUBLIC["channels"])
        self.assertEqual(len(vdl_live.load_public()), shipped)
        blocked = vdl_public_channels.PUBLIC["channels"][0]["iptv_org_id"]
        self.assertEqual(len(vdl_live.load_public({blocked})), shipped - 1)   # blocklist still applies

    def test_switch_off_hides_them(self):
        self.assertEqual(len(vdl_live.load_public(enabled=False)), 0)

    def test_blocklist_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(vdl_live.read_blocklist(d), set())
            self.assertTrue(vdl_live.blocklist_due(d))
            rows = [{"channel": "A.ke", "reason": "dmca"}, {"channel": "B.ke", "reason": "nsfw"}, {"x": 1}]
            got = vdl_live.update_blocklist(d, lambda url: json.dumps(rows).encode())
            self.assertEqual(got, {"A.ke", "B.ke"})
            self.assertEqual(vdl_live.read_blocklist(d), {"A.ke", "B.ke"})
            self.assertFalse(vdl_live.blocklist_due(d))
            self.assertTrue(vdl_live.blocklist_due(d, now=time.time() + 8 * 86400))
            # a broken or empty answer never replaces the list we have
            for bad in (b"[]", b"{}", b"not json"):
                with self.assertRaises(ValueError):
                    vdl_live.update_blocklist(d, lambda url, bad=bad: bad)
            self.assertEqual(vdl_live.read_blocklist(d), {"A.ke", "B.ke"})


class Store(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = vdl_live_store.LiveStore(self.dir.name)

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def test_follow(self):
        self.store.set_following("a", True, now=1)
        self.store.set_following("b", True, now=2)
        self.store.set_following("a", True, now=3)             # again: keeps the first time
        self.assertEqual(self.store.following(), ["b", "a"])
        self.assertTrue(self.store.is_following("a"))
        self.store.set_following("a", False)
        self.assertEqual(self.store.following(), ["b"])

    def test_recent_keeps_the_latest(self):
        for n in range(vdl_live_store.RECENT_KEEP + 5):
            self.store.watched(f"c{n}", now=n + 1)
        self.store.watched("c0", now=1000)
        recent = self.store.recent()
        self.assertEqual(recent[0], "c0")
        self.assertEqual(len(recent), vdl_live_store.RECENT_KEEP)
        self.store.forget_recent()
        self.assertEqual(self.store.recent(), [])

    def test_survives_reopen(self):
        self.store.set_following("a", True)
        self.store.watched("a")
        self.store.close()
        self.store = vdl_live_store.LiveStore(self.dir.name)
        self.assertEqual((self.store.following(), self.store.recent()), (["a"], ["a"]))


class Logos(unittest.TestCase):
    def test_svg_logo_shows_the_placeholder(self):
        # Kivy has no SVG loader: an .svg logo would log a traceback and draw nothing
        for url in ("https://x.org/a/logo.svg", "https://x.org/LOGO.SVG?v=2", "https://x.org/l.svg#a"):
            self.assertEqual(vdl_live.Channel(id="c", logo=url).logo, "", url)
        self.assertEqual(vdl_live.Channel(id="c", logo="https://x.org/logo.png").logo,
                         "https://x.org/logo.png")
        self.assertEqual(vdl_live.Channel(id="c").logo, "")

    def test_shipped_lists_have_no_svg_logo_left(self):
        chans = vdl_live.load_public(enabled=True).channels + vdl_live.load_bundled().channels
        self.assertFalse([c.id for c in chans if c.logo.lower().split("?")[0].endswith(".svg")])
        # Wikipedia's PNG renderings of an SVG (".../Logo.svg/512px-Logo.svg.png") are kept
        self.assertTrue([c for c in chans if c.logo.lower().endswith(".svg.png")])


if __name__ == "__main__":
    unittest.main()
