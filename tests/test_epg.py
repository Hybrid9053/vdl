"""
Live TV programme guide (vdl_epg): XMLTV reading, safety limits, the epg.db
cache, the catalogue's guide rules, and reading guides named by a user's
playlist over a real local web server. All guide data here is made up for the
test; VDL itself never makes up programmes.
"""

import calendar
import gzip
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import vdl_epg  # noqa: E402
import vdl_live  # noqa: E402
import vdl_live_store  # noqa: E402
import vdl_sources  # noqa: E402
from test_my_sources import Server  # noqa: E402

NOW = calendar.timegm((2026, 12, 10, 18, 30, 0, 0, 0, 0))     # 18:30 UTC


def xmltv(programmes, channels=("one.tz",), doctype=True):
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    if doctype:
        head += '<!DOCTYPE tv SYSTEM "xmltv.dtd">\n'
    body = "".join(f'<channel id="{c}"><display-name>Name {c}</display-name></channel>' for c in channels)
    for ch, start, stop, title, *desc in programmes:
        stop_attr = f' stop="{stop}"' if stop else ""
        d = f"<desc lang=\"en\">{desc[0]}</desc>" if desc else ""
        body += (f'<programme start="{start}"{stop_attr} channel="{ch}">'
                 f'<title lang="sw">{title}</title><title lang="en">Other language</title>{d}</programme>')
    return (head + f'<tv generator-info-name="test">{body}</tv>').encode("utf-8")


DAY = [
    ("one.tz", "20261210170000 +0000", "20261210180000 +0000", "Earlier"),
    ("one.tz", "20261210210000 +0300", "20261210220000 +0300", "News at Six", "The day's news"),
    ("one.tz", "20261210190000 +0000", "", "Evening (no end)"),
    ("one.tz", "20261210200000 +0000", "", "Last (no end)"),
    ("two.ke", "20261210180000 +0000", "20261210190000 +0000", "Other channel"),
]


class Times(unittest.TestCase):
    def test_formats(self):
        base = calendar.timegm((2026, 12, 10, 18, 0, 0, 0, 0, 0))
        self.assertEqual(vdl_epg.parse_time("20261210180000 +0000"), base)
        self.assertEqual(vdl_epg.parse_time("20261210210000 +0300"), base)
        self.assertEqual(vdl_epg.parse_time("20261210133000 -0430"), base)
        self.assertEqual(vdl_epg.parse_time("20261210180000"), base)          # no zone = UTC
        self.assertEqual(vdl_epg.parse_time("202612101800"), base)            # no seconds
        self.assertEqual(vdl_epg.parse_time("20261210180000Z"), base)
        self.assertEqual(vdl_epg.parse_time("20261210210000 +03:00"), base)
        for bad in ("", None, "tonight", "2026-12-10 18:00", "20261310180000", "20261210250000"):
            self.assertIsNone(vdl_epg.parse_time(bad), bad)


class Parse(unittest.TestCase):
    def test_programmes(self):
        g = vdl_epg.parse(xmltv(DAY, ("one.tz", "two.ke")), wanted={"one.tz"}, now=NOW)
        self.assertEqual(g["channels"], {"one.tz": "Name one.tz"})            # two.ke not wanted
        got = [(p[3], p[1], p[2]) for p in g["programmes"]]
        h = lambda hour: calendar.timegm((2026, 12, 10, hour, 0, 0, 0, 0, 0))
        self.assertEqual(got, [("Earlier", h(17), h(18)),                     # ended 30 min ago: kept
                               ("News at Six", h(18), h(19)),
                               ("Evening (no end)", h(19), h(20))])            # ends when the next starts
        # the last programme without an end time is dropped: VDL can't know when it ends
        self.assertEqual(g["programmes"][1][4], "The day's news")

    def test_window_and_everything(self):
        old = [("one.tz", "20261209100000 +0000", "20261209110000 +0000", "Yesterday"),
               ("one.tz", "20261225100000 +0000", "20261225110000 +0000", "Christmas")]
        g = vdl_epg.parse(xmltv(old + DAY, ("one.tz", "two.ke")), wanted=None, now=NOW)
        titles = [p[3] for p in g["programmes"]]
        self.assertNotIn("Yesterday", titles)
        self.assertNotIn("Christmas", titles)                                  # beyond 3 days ahead
        self.assertIn("Other channel", titles)

    def test_gzip(self):
        g = vdl_epg.parse(gzip.compress(xmltv(DAY)), wanted={"one.tz"}, now=NOW)
        self.assertEqual(len(g["programmes"]), 3)

    def test_not_a_guide(self):
        for data in (b"", b"<html><body>Not found</body></html>", b"#EXTM3U\n", b"\x00\x01binary",
                     b'<?xml version="1.0"?><rss><channel/></rss>'):
            with self.assertRaises(vdl_epg.GuideError, msg=data):
                vdl_epg.parse(data, now=NOW)

    def test_damaged(self):
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.parse(b'<tv><programme start="x"', now=NOW)
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.parse(b"\x1f\x8b\x08\x00garbage", now=NOW)

    def test_cut_off_download_keeps_what_was_read(self):
        data = xmltv(DAY)
        cut = data[:data.index(b"Other channel") - 60]
        g = vdl_epg.parse(cut, wanted={"one.tz"}, now=NOW)
        self.assertIn("News at Six", [p[3] for p in g["programmes"]])

    def test_entities_refused(self):
        bomb = (b'<?xml version="1.0"?><!DOCTYPE tv [<!ENTITY a "aaaaaaaaaa">'
                b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]><tv><channel id="x">'
                b'<display-name>&b;</display-name></channel></tv>')
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.parse(bomb, now=NOW)
        external = (b'<?xml version="1.0"?><!DOCTYPE tv [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                    b'<tv><channel id="x"><display-name>&x;</display-name></channel></tv>')
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.parse(external, now=NOW)

    def test_size_limits(self):
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.unpack(b"x" * 101, limit=100)
        with self.assertRaises(vdl_epg.GuideError):
            vdl_epg.unpack(gzip.compress(b"x" * 10000), limit=100)

    def test_text_is_cleaned_and_limited(self):
        long = "word " * 500
        g = vdl_epg.parse(xmltv([("one.tz", "20261210180000", "20261210190000", "  A \n title ", long)]),
                          now=NOW)
        _, _, _, title, desc = g["programmes"][0]
        self.assertEqual(title, "A title")
        self.assertLessEqual(len(desc), vdl_epg.MAX_DESC)

    def test_untitled_programme_still_ends_the_one_before(self):
        # found in a real guide (EITB): short untitled slots between programmes
        g = vdl_epg.parse(xmltv([("one.tz", "20261210180000", "", "First"),
                                 ("one.tz", "20261210185500", "", ""),            # untitled, 5 minutes
                                 ("one.tz", "20261210190000", "20261210200000", "Second")]), now=NOW)
        h = lambda hour, minute=0: calendar.timegm((2026, 12, 10, hour, minute, 0, 0, 0, 0))  # noqa: E731
        self.assertEqual([(p[3], p[1], p[2]) for p in g["programmes"]],
                         [("First", h(18), h(18, 55)), ("Second", h(19), h(20))])

    def test_programme_without_title_or_time_is_skipped(self):
        g = vdl_epg.parse(xmltv([("one.tz", "20261210180000", "20261210190000", ""),
                                 ("one.tz", "soon", "20261210190000", "No time")]), now=NOW)
        self.assertEqual(g["programmes"], [])


class Store(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.guides = vdl_epg.GuideStore(self.dir.name)
        self.guides.save("https://g.example.org/a.xml",
                         vdl_epg.parse(xmltv(DAY), wanted={"one.tz"}, now=NOW), now=NOW)

    def tearDown(self):
        self.guides.close()
        self.dir.cleanup()

    def test_now_next_and_schedule(self):
        urls = ["https://g.example.org/a.xml"]
        current, upcoming = self.guides.now_next("ONE.tz", urls, now=NOW)    # ids match without case
        self.assertEqual(current["title"], "News at Six")
        self.assertTrue(current["now"])
        self.assertEqual(upcoming["title"], "Evening (no end)")
        self.assertEqual([p["title"] for p in self.guides.schedule("one.tz", urls, now=NOW)],
                         ["News at Six", "Evening (no end)"])                 # ended ones not shown

    def test_nothing_known_means_nothing_shown(self):
        urls = ["https://g.example.org/a.xml"]
        self.assertEqual(self.guides.schedule("two.ke", urls, now=NOW), [])   # not wanted, not saved
        self.assertEqual(self.guides.schedule("", urls, now=NOW), [])
        self.assertEqual(self.guides.schedule("one.tz", [], now=NOW), [])
        self.assertEqual(self.guides.schedule("one.tz", ["https://other.example.org/x.xml"], now=NOW), [])
        later = NOW + 5 * 3600                                                 # guide has run out
        self.assertEqual(self.guides.now_next("one.tz", urls, now=later), (None, None))
        gap = calendar.timegm((2026, 12, 10, 16, 30, 0, 0, 0, 0))               # before the first one
        current, upcoming = self.guides.now_next("one.tz", urls, now=gap)
        self.assertIsNone(current)
        self.assertEqual(upcoming["title"], "Earlier")

    def test_overlapping_guides_keep_one_programme_per_time(self):
        self.guides.save("https://g.example.org/b.xml", vdl_epg.parse(xmltv(
            [("one.tz", "20261210180000", "20261210190000", "Same slot, other guide")]), now=NOW), now=NOW)
        titles = [p["title"] for p in self.guides.schedule(
            "one.tz", ["https://g.example.org/a.xml", "https://g.example.org/b.xml"], now=NOW)]
        self.assertEqual(len(titles), 2)

    def test_problem_keeps_programmes_and_due(self):
        url = "https://g.example.org/a.xml"
        self.assertFalse(self.guides.due(url, now=NOW + 60))
        self.guides.set_problem(url, "Nothing was found", now=NOW + 60)
        self.assertEqual(self.guides.status(url)["problem"], "Nothing was found")
        self.assertEqual(len(self.guides.schedule("one.tz", [url], now=NOW)), 2)
        self.assertTrue(self.guides.due(url, now=NOW + 60 + vdl_epg.STALE_AFTER))
        self.assertTrue(self.guides.due("https://never.example.org/x.xml"))

    def test_keep_only_and_drop_old(self):
        self.guides.keep_only([])
        self.assertIsNone(self.guides.status("https://g.example.org/a.xml"))
        self.assertEqual(self.guides.schedule("one.tz", ["https://g.example.org/a.xml"], now=NOW), [])

    def test_cache_survives_reopen(self):
        self.guides.close()
        self.guides = vdl_epg.GuideStore(self.dir.name)
        self.assertEqual(len(self.guides.schedule("one.tz", ["https://g.example.org/a.xml"], now=NOW)), 2)


def entry(**extra):
    base = {"id": "test.one", "name": "Test One", "stream": "https://tv.example.org/one.m3u8",
            "authorization": {"class": "A", "evidence": "https://example.org/terms", "checked": "2026-12-10"}}
    base.update(extra)
    return base


class CatalogueGuide(unittest.TestCase):
    def test_guide_rules(self):
        ch, why = vdl_live.check_channel(entry(guide={"url": "https://g.example.org/tv.xml", "id": "one.tz"}))
        self.assertIsNone(why)
        self.assertEqual((ch.guide_url, ch.tvg_id, ch.has_guide), ("https://g.example.org/tv.xml", "one.tz", True))
        ch, _ = vdl_live.check_channel(entry())
        self.assertEqual((ch.guide_url, ch.tvg_id, ch.has_guide), ("", "", False))
        for bad in ({"url": "http://g.example.org/tv.xml", "id": "x"},
                    {"url": "https://g.example.org/tv.xml"},
                    {"url": "https://www.youtube.com/x", "id": "x"},
                    {"id": "x"}, "https://g.example.org/tv.xml"):
            ch, why = vdl_live.check_channel(entry(guide=bad))
            self.assertIsNone(ch, bad)


class FromSources(unittest.TestCase):
    """A playlist naming its guide (url-tvg): the guide is read for that source's channels."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = vdl_live_store.LiveStore(self.dir.name)
        self.guides = vdl_epg.GuideStore(self.dir.name)
        self.files = {"/guide.xml": xmltv(DAY), "/guide.xml.gz": gzip.compress(xmltv(DAY)),
                      "/page.html": b"<html>Sign in</html>", "/refused.xml": 403}
        self.server = Server(self.files)

    def tearDown(self):
        self.server.close()
        self.guides.close()
        self.store.close()
        self.dir.cleanup()

    def add(self, guide_path, tvg_id="one.tz"):
        url = self.server.base + guide_path
        playlist = (f'#EXTM3U url-tvg="{url}"\n#EXTINF:-1 tvg-id="{tvg_id}",One\n'
                    "https://tv.example.org/one.m3u8\n#EXTINF:-1,No id\nhttps://tv.example.org/two.m3u8\n")
        self.files["/list.m3u"] = playlist.encode()
        sid, _ = vdl_sources.add(self.store, self.server.base + "/list.m3u")
        return sid, url

    def test_guide_read_and_matched_by_id_only(self):
        sid, url = self.add("/guide.xml.gz")
        self.assertEqual(vdl_sources.guide_wanted(self.store), {url: {"one.tz"}})
        self.assertEqual(vdl_sources.update_guides(self.store, self.guides, now=NOW), [])
        one, two = self.store.source_channels(sid)
        self.assertEqual(self.guides.now_next(one["tvg_id"], [url], now=NOW)[0]["title"], "News at Six")
        self.assertEqual(two["tvg_id"], "")                     # no id: no guide, nothing guessed
        # not due again until it is stale
        self.files["/guide.xml.gz"] = 500
        self.assertEqual(vdl_sources.update_guides(self.store, self.guides, now=NOW + 60), [])

    def test_unavailable_guides_are_reported_and_old_data_kept(self):
        sid, url = self.add("/guide.xml")
        vdl_sources.update_guides(self.store, self.guides, now=NOW)
        for broken in (403, 500, b"<html>Sign in</html>", b"<tv><programme", None):
            if broken is None:
                del self.files["/guide.xml"]                    # 404
            else:
                self.files["/guide.xml"] = broken
            problems = vdl_sources.update_guides(self.store, self.guides, force=True, now=NOW)
            self.assertEqual(len(problems), 1, broken)
            self.assertTrue(self.guides.status(url)["problem"])
            self.assertEqual(self.guides.now_next("one.tz", [url], now=NOW)[0]["title"], "News at Six")

    def test_unreachable_guide(self):
        sid, url = self.add("/guide.xml")
        self.server.close()
        problems = vdl_sources.update_guides(self.store, self.guides, now=NOW)
        self.assertIn("couldn't reach", problems[0][1])
        self.server = Server(self.files)                        # for tearDown

    def test_no_ids_means_no_download(self):
        self.add("/refused.xml", tvg_id="")
        self.assertEqual(vdl_sources.guide_wanted(self.store), {})
        self.assertEqual(vdl_sources.update_guides(self.store, self.guides, now=NOW), [])

    def test_removing_the_source_forgets_its_guide(self):
        sid, url = self.add("/guide.xml")
        vdl_sources.update_guides(self.store, self.guides, now=NOW)
        self.store.remove_source(sid)
        vdl_sources.update_guides(self.store, self.guides, now=NOW)
        self.assertIsNone(self.guides.status(url))

    def test_catalogue_guides(self):
        cat = vdl_live.Catalogue({"schema": 1, "channels": [
            entry(guide={"url": self.server.base.replace("http", "https") + "/x.xml", "id": "One.TZ"})]})
        self.assertEqual(list(vdl_sources.guide_wanted(self.store, cat).values()), [{"one.tz"}])


if __name__ == "__main__":
    unittest.main()
