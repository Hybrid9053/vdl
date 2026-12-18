"""Photos from social posts (3.1.1): offline tests, no network needed.

Fixtures are shaped like the yt-dlp output seen on 2026-12-18 for real
Pinterest / Instagram posts, and like the X / Reddit data yt-dlp reads.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_photos as photos  # noqa: E402

PIN = "https://i.pinimg.com/{}/e9/d8/77/e9d87720364fdc2d8760e198aa4ca069.{}"


def pinterest_photo_pin():
    return {"id": "649996158762108493", "title": "Salad", "extractor_key": "Pinterest", "formats": [],
            "thumbnails": [
                {"url": PIN.format("564x", "jpg"), "width": 564, "height": 752},
                {"url": PIN.format("736x", "jpg"), "width": 736, "height": 981},
                {"url": PIN.format("600x315", "jpg"), "width": 600, "height": 315},
                {"url": PIN.format("originals", "jpg"), "width": 1200, "height": 1600},
            ]}


IG = "https://instagram.fdar1-1.fna.fbcdn.net/v/t51/{}_n.jpg?stp=dst-jpg_e35&_nc_ht=x"


def instagram_photo_post():
    # yt-dlp lists Instagram's candidates without sizes, worst first (reversed)
    return {"id": "CAqKv9BlIGB", "title": "Video by tomashavel", "extractor_key": "Instagram",
            "formats": [], "http_headers": {"Referer": "https://www.instagram.com/"},
            "thumbnails": [{"url": IG.format("small")}, {"url": IG.format("medium")},
                           {"url": IG.format("full")}]}


class BestPhoto(unittest.TestCase):
    def test_largest_picture(self):
        self.assertEqual(photos.best_photo(pinterest_photo_pin()["thumbnails"])["url"],
                         PIN.format("originals", "jpg"))

    def test_heic_only_when_nothing_else(self):
        thumbs = pinterest_photo_pin()["thumbnails"]
        thumbs[-1] = {"url": PIN.format("originals", "heic"), "width": 4284, "height": 5712}
        self.assertEqual(photos.best_photo(thumbs)["url"], PIN.format("736x", "jpg"))
        self.assertEqual(photos.best_photo(thumbs[-1:])["url"], PIN.format("originals", "heic"))

    def test_unsized_takes_the_last(self):
        self.assertEqual(photos.best_photo(instagram_photo_post()["thumbnails"])["url"], IG.format("full"))

    def test_nothing(self):
        self.assertIsNone(photos.best_photo([]))
        self.assertIsNone(photos.best_photo(None))
        self.assertIsNone(photos.best_photo([{"width": 5}, "x"]))

    def test_ext_from_link(self):
        self.assertEqual(photos.photo_ext(IG.format("full")), "jpg")
        self.assertEqual(photos.photo_ext(PIN.format("originals", "heic")), "heic")
        self.assertEqual(photos.photo_ext("https://pbs.twimg.com/media/Abc.png?name=orig"), "png")
        self.assertEqual(photos.photo_ext("https://pbs.twimg.com/media/Abc?format=webp&name=orig"), "webp")
        self.assertEqual(photos.photo_ext("https://example.com/no-extension"), "jpg")
        self.assertEqual(photos.photo_ext("https://i.redd.it/x.JPEG"), "jpg")


class AddPhotoFormat(unittest.TestCase):
    def test_pinterest_photo_pin(self):
        info = photos.add_photo_format(pinterest_photo_pin())
        self.assertTrue(photos.is_photo(info))
        (f,) = info["formats"]
        self.assertEqual((f["format_id"], f["url"], f["ext"]), ("photo", PIN.format("originals", "jpg"), "jpg"))
        self.assertEqual((f["vcodec"], f["acodec"]), ("none", "none"))
        self.assertEqual(info["title"], "Salad")

    def test_instagram_title_and_referer(self):
        info = photos.add_photo_format(instagram_photo_post())
        self.assertEqual(info["title"], "Photo by tomashavel")
        self.assertEqual(info["formats"][0]["http_headers"], {"Referer": "https://www.instagram.com/"})

    def test_untitled_photo_is_named_as_a_photo(self):
        info = photos.add_photo_format(dict(pinterest_photo_pin(), title=""))
        self.assertEqual(info["title"], "Pinterest photo 649996158762108493")

    def test_videos_untouched(self):
        info = {"extractor_key": "Pinterest", "formats": [{"format_id": "V_720P", "url": "u"}],
                "thumbnails": pinterest_photo_pin()["thumbnails"]}
        self.assertIs(photos.add_photo_format(info), info)
        self.assertFalse(photos.is_photo(info))

    def test_direct_media_untouched(self):
        info = {"extractor_key": "Generic", "url": "https://x/y.jpg", "direct": True, "ext": "jpg"}
        self.assertFalse(photos.is_photo(photos.add_photo_format(info)))

    def test_other_sites_untouched(self):
        info = dict(pinterest_photo_pin(), extractor_key="Youtube")
        self.assertFalse(photos.is_photo(photos.add_photo_format(info)))

    def test_no_picture(self):
        info = {"extractor_key": "Instagram", "formats": [], "thumbnails": []}
        self.assertFalse(photos.is_photo(photos.add_photo_format(info)))

    def test_input_not_changed(self):
        info = pinterest_photo_pin()
        photos.add_photo_format(info)
        self.assertEqual(info["formats"], [])


class WithoutVideo(unittest.TestCase):
    def test_photo_site_post_without_formats(self):
        self.assertTrue(photos.without_video(pinterest_photo_pin()))
        self.assertFalse(photos.without_video(photos.add_photo_format(pinterest_photo_pin())))
        self.assertFalse(photos.without_video(dict(pinterest_photo_pin(), extractor_key="Vimeo")))
        self.assertFalse(photos.without_video({"_type": "playlist", "extractor_key": "Instagram"}))
        self.assertFalse(photos.without_video({"extractor_key": "Reddit", "url": "https://i.redd.it/a.jpg"}))
        self.assertFalse(photos.without_video(None))


class Items(unittest.TestCase):
    def carousel(self):
        entry = instagram_photo_post()
        return {"_type": "playlist", "id": "DgqWNw3Fb0i", "title": "Post by nbcnews",
                "extractor_key": "Instagram",
                "entries": [dict(entry, id="A"), dict(entry, id="B", formats=[{"format_id": "dash", "url": "v"}]),
                            dict(entry, id="C")]}

    def test_item_links(self):
        url = "https://www.instagram.com/p/DgqWNw3Fb0i/"
        self.assertEqual(photos.item_links(self.carousel(), url),
                         [url + "#vdl-item=1", url + "#vdl-item=2", url + "#vdl-item=3"])

    def test_item_links_only_for_entries_without_links(self):
        info = {"_type": "playlist", "entries": [{"url": "https://a"}, {"webpage_url": "https://b"}]}
        self.assertEqual(photos.item_links(info, "https://x"), [])

    def test_split_and_pick(self):
        self.assertEqual(photos.split_item("https://www.instagram.com/p/X/#vdl-item=2"),
                         ("https://www.instagram.com/p/X/", 2))
        self.assertEqual(photos.split_item("https://www.instagram.com/p/X/"),
                         ("https://www.instagram.com/p/X/", None))
        self.assertEqual(photos.split_item("https://a/#vdl-item=0"), ("https://a/", None))
        picked = photos.pick_item(self.carousel(), 3)
        self.assertEqual(picked["id"], "C")
        self.assertEqual(picked["extractor_key"], "Instagram")
        self.assertIsNone(photos.pick_item(self.carousel(), 9))
        single = instagram_photo_post()
        self.assertIs(photos.pick_item(single, 1), single)
        self.assertIsNone(photos.pick_item(single, 2))


class FixLink(unittest.TestCase):
    def test_pinterest_dashes(self):
        self.assertEqual(photos.fix_link("https://in.pinterest.com/pin/--560627853626577913/"),
                         "https://in.pinterest.com/pin/560627853626577913/")
        same = "https://www.pinterest.com/pin/some-title--560627853626577913/"
        self.assertEqual(photos.fix_link(same), same)

    def test_x_photo_number(self):
        self.assertEqual(photos.fix_link("https://x.com/nasa/status/1867/photo/2"),
                         "https://x.com/nasa/status/1867#vdl-item=2")
        self.assertEqual(photos.fix_link("https://twitter.com/nasa/status/1867/photo/1?s=20"),
                         "https://twitter.com/nasa/status/1867#vdl-item=1")
        video = "https://x.com/nasa/status/1867/video/1"
        self.assertEqual(photos.fix_link(video), video)

    def test_others_untouched(self):
        for u in ("https://www.youtube.com/watch?v=x", "magnet:?xt=urn:btih:abc", "", None):
            self.assertEqual(photos.fix_link(u), u)


class XPhotos(unittest.TestCase):
    STATUS = {"extended_entities": {"media": [
        {"type": "photo", "id_str": "1", "media_url_https": "https://pbs.twimg.com/media/One.jpg",
         "original_info": {"width": 4000, "height": 3000}},
        {"type": "video", "id_str": "2", "media_url_https": "https://pbs.twimg.com/thumb/Two.jpg"},
        {"type": "photo", "id_str": "3", "media_url_https": "https://pbs.twimg.com/media/Three.png"},
    ]}}

    def test_photos_from_tweet(self):
        got = photos.x_photos(self.STATUS)
        self.assertEqual([p["url"] for p in got],
                         ["https://pbs.twimg.com/media/One.jpg?name=orig",
                          "https://pbs.twimg.com/media/Three.png?name=orig"])
        self.assertEqual((got[0]["width"], got[0]["height"]), (4000, 3000))

    def test_syndication_shape(self):          # yt-dlp turns mediaDetails into the same list
        self.assertEqual(photos.x_photos({}), [])
        self.assertEqual(photos.x_photos({"extended_entities": {"media": [{"type": "photo"}]}}), [])

    def test_info_for_tweet(self):
        tweet = {"id": "1867", "title": "NASA - Hello", "extractor_key": "Twitter", "formats": []}
        one = photos.with_x_photos(tweet, {"extended_entities": {"media": self.STATUS["extended_entities"]["media"][:1]}})
        self.assertTrue(photos.is_photo(one))
        self.assertEqual(one["formats"][0]["url"], "https://pbs.twimg.com/media/One.jpg?name=orig")
        many = photos.with_x_photos(tweet, self.STATUS)
        self.assertEqual(many["_type"], "playlist")
        self.assertEqual([e["id"] for e in many["entries"]], ["1867-1", "1867-2"])
        self.assertTrue(all(photos.is_photo(photos.add_photo_format(e)) for e in many["entries"]))
        self.assertIs(photos.with_x_photos(tweet, {}), tweet)


class RedditGallery(unittest.TestCase):
    POST = {"is_gallery": True,
            "gallery_data": {"items": [{"media_id": "b2"}, {"media_id": "a1"}]},
            "media_metadata": {
                "a1": {"e": "Image", "m": "image/png", "s": {"u": "https://preview.redd.it/a1.png?width=800&amp;s=z", "x": 800, "y": 600}},
                "b2": {"e": "Image", "m": "image/jpg", "s": {"u": "https://preview.redd.it/b2.jpg?width=1080&amp;s=y", "x": 1080, "y": 1350}},
                "c3": {"e": "RedditVideo"}}}

    def test_pictures_in_gallery_order(self):
        got = photos.reddit_gallery(self.POST)
        self.assertEqual([p["url"] for p in got],
                         ["https://preview.redd.it/b2.jpg?width=1080&s=y",
                          "https://preview.redd.it/a1.png?width=800&s=z"])
        self.assertEqual((got[0]["width"], got[0]["height"]), (1080, 1350))

    def test_not_a_gallery(self):
        self.assertEqual(photos.reddit_gallery({}), [])
        self.assertEqual(photos.reddit_gallery({"is_gallery": True, "media_metadata": {}}), [])

    def test_info_for_gallery(self):
        post = {"id": "abc", "title": "Look", "extractor_key": "Reddit", "formats": [], "thumbnails": []}
        many = photos.with_pictures(post, photos.reddit_gallery(self.POST))
        self.assertEqual([e["id"] for e in many["entries"]], ["abc-1", "abc-2"])
        self.assertEqual(many["entries"][1]["formats"][0]["ext"], "png")


class ItemsInHistory(unittest.TestCase):
    """Each item of a post is its own download: the history key keeps "#vdl-item=N"
    (other #fragments are still ignored)."""

    def test_keys_differ_per_item(self):
        import vdl_store
        post = "https://www.instagram.com/p/DgqWNw3Fb0i/"
        keys = {vdl_store.normalize_url(f"{post}#vdl-item={n}") for n in (1, 2, 3)}
        self.assertEqual(len(keys), 3)
        self.assertEqual(vdl_store.normalize_url(post + "#comments"), vdl_store.normalize_url(post))

    def test_store_accepts_every_item(self):
        import tempfile
        import vdl_store
        with tempfile.TemporaryDirectory() as d:
            store = vdl_store.Store(os.path.join(d, "vdl.db"))
            post = "https://www.instagram.com/p/DgqWNw3Fb0i/"
            ids = [store.create_item(f"{post}#vdl-item={n}", state=vdl_store.QUEUED) for n in (1, 2)]
            self.assertEqual(len(set(ids)), 2)
            store.close()


class Library(unittest.TestCase):
    def test_photos_category(self):
        for name in ("a.jpg", "b.JPEG", "c.png", "d.webp", "e.gif", "f.heic"):
            self.assertEqual(core.classify_file(name), ("photo", "Photos"), name)
        self.assertEqual(core.classify_file("v.mp4"), ("video", "Video"))
        self.assertEqual(core.classify_file("x.zip"), ("file", "Files"))

    def test_store_knows_photos(self):
        import vdl_store
        self.assertIn("Photos", vdl_store.Store.CATEGORIES)


class Preview(unittest.TestCase):
    """Collect's Preview: a photo shows one choice "Photo (JPG)"; a post with
    several items shows one entry per item (links with #vdl-item=N)."""

    def probe(self, info, url="https://www.instagram.com/p/X/"):
        from unittest import mock
        import vdl_sense
        with mock.patch.object(core, "_read_post", return_value=(info, [])), \
                mock.patch.object(vdl_sense, "content_length", return_value=1234):
            return vdl_sense.probe(url)

    def test_photo(self):
        got = self.probe(photos.add_photo_format(instagram_photo_post()))
        self.assertEqual(got["kind"], "photo")
        self.assertEqual(got["qualities"], [{"key": "best", "label": "Photo (JPG)", "size": 1234, "height": None}])
        self.assertEqual(got["title"], "Photo by tomashavel")

    def test_post_with_items(self):
        entry = photos.add_photo_format(instagram_photo_post())
        post = {"_type": "playlist", "title": "Post by nbcnews", "extractor_key": "Instagram",
                "entries": [entry, entry]}
        got = self.probe(post)
        self.assertEqual(got["kind"], "playlist")
        self.assertEqual([e["url"] for e in got["entries"]],
                         ["https://www.instagram.com/p/X/#vdl-item=1", "https://www.instagram.com/p/X/#vdl-item=2"])

    def test_one_item_of_a_post(self):
        entry = dict(instagram_photo_post(), id="B")
        post = {"_type": "playlist", "extractor_key": "Instagram", "entries": [instagram_photo_post(), entry]}
        got = self.probe(post, "https://www.instagram.com/p/X/#vdl-item=2")
        self.assertEqual((got["kind"], got["video_id"]), ("photo", "B"))


class AndroidHlsPair(unittest.TestCase):
    """Android (no ffmpeg): a site that offers only separate HLS video + audio
    (Pinterest video pins) is merged like YouTube's separate streams."""
    PINTEREST = [  # shaped like yt-dlp's formats for pin 676736281556485178
        {"format_id": "V_HLSV3_MOBILE-audio1-1", "ext": "mp4", "vcodec": "none", "acodec": None,
         "protocol": "m3u8_native"},
        {"format_id": "V_HLSV3_MOBILE-501", "ext": "mp4", "vcodec": "avc1.64081E", "acodec": "none",
         "protocol": "m3u8_native", "width": 360, "height": 640, "tbr": 501},
        {"format_id": "V_HLSV3_MOBILE-1465", "ext": "mp4", "vcodec": "avc1.64081F", "acodec": "none",
         "protocol": "m3u8_native", "width": 720, "height": 1280, "tbr": 1466},
    ]

    def test_pinterest_hls_pair_is_merged(self):
        self.assertEqual(core.choose_formats(self.PINTEREST, "best", can_mux=True),
                         ("mux", "V_HLSV3_MOBILE-1465", "V_HLSV3_MOBILE-audio1-1"))
        self.assertEqual(core.choose_formats(self.PINTEREST, "480", can_mux=True),
                         ("mux", "V_HLSV3_MOBILE-501", "V_HLSV3_MOBILE-audio1-1"))

    def test_not_without_merging(self):
        self.assertEqual(core.choose_formats(self.PINTEREST, "best", can_mux=False), ("single", "best"))

    def test_combined_hls_still_one_file(self):
        combined = self.PINTEREST + [{"format_id": "hls-720", "ext": "mp4", "vcodec": "avc1", "acodec": None,
                                      "protocol": "m3u8_native", "height": 720}]
        self.assertEqual(core.choose_formats(combined, "best", can_mux=True), ("single", "best"))

    def test_direct_pair_still_preferred(self):
        direct = self.PINTEREST + [
            {"format_id": "v", "ext": "mp4", "vcodec": "avc1.4d", "acodec": "none", "protocol": "https", "height": 720},
            {"format_id": "a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "protocol": "https"}]
        self.assertEqual(core.choose_formats(direct, "best", can_mux=True), ("mux", "v", "a"))

    def test_ids_match_yt_dlps_after_processing(self):
        # Pin 560627853626577913: the unprocessed audio id has a space, which
        # yt-dlp turns into "_" while processing - asking for the raw id gave
        # "Requested format is not available" on Android.
        formats = [dict(f) for f in self.PINTEREST]
        formats[0]["format_id"] = "V_HLSV3_MOBILE-program_audio_0-Alternate Audio"
        formats.append({"format_id": "a,b/c+d[e](f)", "vcodec": "none", "acodec": "none"})
        core.make_format_ids_unique(formats)
        self.assertEqual(formats[0]["format_id"], "V_HLSV3_MOBILE-program_audio_0-Alternate_Audio")
        self.assertEqual(formats[-1]["format_id"], "a_b_c_d_e__f_")
        self.assertEqual(core.choose_formats(formats, "best", can_mux=True),
                         ("mux", "V_HLSV3_MOBILE-1465", "V_HLSV3_MOBILE-program_audio_0-Alternate_Audio"))


class ChunkSize(unittest.TestCase):
    """10 MB HTTP chunks are for YouTube only: with them yt-dlp breaks Pinterest's
    HLS byte-range videos ("Conflicting range. (start=284648 > end=284647)")."""

    def test_only_youtube_is_chunked(self):
        import tempfile
        m = core.DownloadManager(tempfile.gettempdir(), archive=False)
        yt = m._base_opts(core.Job(1, "https://www.youtube.com/watch?v=abc"))
        self.assertEqual(yt["http_chunk_size"], 10 * 1024 * 1024)
        for url in ("https://in.pinterest.com/pin/676736281556485178/", "https://www.instagram.com/p/x/",
                    "https://example.com/file.mp4"):
            with self.subTest(url=url):
                self.assertNotIn("http_chunk_size", m._base_opts(core.Job(2, url)))


class Unreachable(unittest.TestCase):
    def test_blocked_site_message(self):
        raw = ("[twitter] 665: Unable to download JSON metadata: (<HTTPSConnection(host='api.x.com', "
               "port=443) at 0x7f>, 'Connection to api.x.com timed out. (connect timeout=20.0)')")
        msg = core.unreachable_message(raw)
        self.assertIn("could not reach x.com", msg)
        self.assertIn("VPN", msg)
        raw2 = "Unable to download webpage: HTTPSConnectionPool(host='www.tumblr.com', port=443): Read timed out."
        self.assertIn("could not reach tumblr.com", core.unreachable_message(raw2))

    def test_other_errors_unchanged(self):
        self.assertIsNone(core.unreachable_message("HTTP Error 404: Not Found"))
        self.assertIsNone(core.unreachable_message(""))
        self.assertIsNone(core.unreachable_message(None))


if __name__ == "__main__":
    unittest.main()
