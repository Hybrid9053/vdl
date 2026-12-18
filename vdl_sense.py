"""
vdl_sense.py - "Sense": understand a link before downloading it.

probe(url) reads the link's information WITHOUT downloading the media:
kind (video / playlist / torrent), title, site, channel, length, thumbnail,
and for videos the qualities VDL can download with an estimated size for
each - estimated with the same format choice the download itself makes
(vdl_core.choose_formats), so the preview matches what is saved.
"""

import os
import re
import urllib.parse
import urllib.request

import yt_dlp
from yt_dlp.utils import determine_ext, determine_protocol

import vdl_core as core
import vdl_photos
import vdl_subtitles
import vdl_torrent

MAX_PLAYLIST_ENTRIES = 200
DEFAULT = object()          # "use this device's setting" (None means "no ffmpeg")
THUMB_MAX_BYTES = 600 * 1024
THUMB_TARGET_WIDTH = 320


class _Quiet:
    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        self.last_error = msg.replace("ERROR: ", "").strip()


# ----------------------------------------------------------------- sizes
def _height(f):
    sides = [v for v in (f.get("width"), f.get("height")) if v]
    return min(sides) if sides else 0


def _size(f, duration):
    """Bytes of one format: exact, approximate, or from bitrate x duration."""
    if not f:
        return None
    size = f.get("filesize") or f.get("filesize_approx")
    if size:
        return int(size)
    tbr = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0))
    if tbr and duration:
        return int(tbr * 1000 / 8 * duration)
    return None


def _by_id(formats):
    return {str(f.get("format_id")): f for f in formats}


def estimate(formats, quality, duration=None, ffmpeg=DEFAULT, can_mux=DEFAULT):
    """(estimated bytes or None, resolution or None) of what VDL would download."""
    ffmpeg = core.FFMPEG if ffmpeg is DEFAULT else ffmpeg
    can_mux = core.IS_ANDROID if can_mux is DEFAULT else can_mux
    formats = [f for f in formats if f.get("format_id")]
    if not formats:
        return None, None
    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]

    def best_audio():
        return max(audio, key=lambda f: ((f.get("language_preference") or 0), f.get("abr") or f.get("tbr") or 0),
                   default=None)

    if ffmpeg:                                       # desktop: best video <= limit + best audio
        if quality == "audio":
            return _size(best_audio(), duration), None
        limit = core.QUALITIES[quality][1] or 100000
        video = [f for f in formats if f.get("vcodec") not in (None, "none") and 0 < _height(f) <= limit]
        best = max(video, key=lambda f: (_height(f), f.get("tbr") or 0), default=None)
        if not best:
            return None, None
        size = _size(best, duration)
        if best.get("acodec") in (None, "none"):
            extra = _size(best_audio(), duration)
            size = size + extra if size and extra else size
        return size, _height(best)
    plan = core.choose_formats(formats, quality, can_mux=can_mux)
    ids = _by_id(formats)
    picked = [ids.get(str(i)) for i in plan[1:]]
    if not all(picked):                              # a format spec, not an id: unknown
        return None, None
    sizes = [_size(f, duration) for f in picked]
    total = sum(sizes) if all(sizes) else None
    heights = [_height(f) for f in picked if f.get("vcodec") not in (None, "none")]
    return total, (max(heights) if heights else None)


def qualities(formats, duration=None, ffmpeg=DEFAULT, can_mux=DEFAULT):
    """The quality choices that make sense for this video, with estimated sizes."""
    if len(formats) == 1:                            # a single file: no choice to make
        f = formats[0]
        return [{"key": "best", "label": "Original file", "size": _size(f, duration),
                 "height": _height(f) or None}]
    top = max((_height(f) for f in formats if f.get("vcodec") not in (None, "none")), default=0)
    out, seen = [], set()
    for key, (label, limit) in core.QUALITIES.items():
        if isinstance(limit, int) and top and limit >= top:
            continue                                 # same as "Best available"
        size, height = estimate(formats, key, duration, ffmpeg, can_mux)
        if key != "audio" and key != "best" and (height, size) in seen:
            continue                                 # this limit changes nothing
        seen.add((height, size))
        if key == "audio" and not any(f.get("vcodec") == "none" for f in formats):
            continue
        # label = what will really be downloaded (e.g. "480p" may give a 360p file)
        out.append({"key": key, "label": f"{height}p" if key != "audio" and height else label,
                    "size": size, "height": height})
    return out


site_name = core.site_name


def content_length(url, timeout=8):
    """Size of a plain HTTP file from the server (HEAD request, no download)."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=core.ssl_context()) as resp:
            n = int(resp.headers.get("Content-Length") or 0)
            return n or None
    except Exception:
        return None


# ----------------------------------------------------------------- thumbnails
def pick_thumbnail(info):
    """A small JPEG/PNG thumbnail URL (around 320 px wide) for previews."""
    thumbs = [t for t in (info.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
    usable = [t for t in thumbs if re.search(r"\.(jpe?g|png)(\?|$)", t["url"], re.I)] or thumbs
    if usable:
        sized = [t for t in usable if t.get("width")]
        if sized:
            return min(sized, key=lambda t: abs(t["width"] - THUMB_TARGET_WIDTH))["url"]
        if info.get("extractor_key") == "Youtube" and info.get("id"):
            return f"https://i.ytimg.com/vi/{info['id']}/mqdefault.jpg"
        return usable[-1]["url"]
    return info.get("thumbnail")


def download_thumbnail(url, path, timeout=10):
    """Save a thumbnail (at most THUMB_MAX_BYTES). Returns the path or None."""
    if not url or not url.lower().startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=core.ssl_context()) as resp:
            ctype = resp.headers.get("Content-Type", "")
            if ctype and not ctype.startswith("image/"):
                return None
            data = resp.read(THUMB_MAX_BYTES + 1)
        if len(data) > THUMB_MAX_BYTES or len(data) < 100:
            return None
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        return path
    except Exception:
        return None


# ----------------------------------------------------------------- probe
def _torrent(url):
    name = None
    if url.lower().startswith("magnet:"):
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        name = (params.get("dn") or [None])[0]
    else:
        name = os.path.basename(urllib.parse.unquote(urllib.parse.urlsplit(url).path))
    return {"kind": "torrent", "title": name or "Torrent", "site": "Torrent", "qualities": []}


def _opts(logger):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 15,
            "extractor_retries": 2, "logger": logger, "noplaylist": False}
    if core.JS_RUNTIME:
        opts["js_runtimes"] = {"deno": {}, "node": {}}
        opts["remote_components"] = ["ejs:github"]
    return opts


def probe(url):
    """
    Information about a link, as a dict:
      kind: 'video' | 'playlist' | 'torrent', title, site, video_id, uploader,
      duration, thumbnail (URL), qualities [{key, label, size, height}],
      entries [{url, title, duration, thumbnail}] for playlists,
      error: a user-readable reason if the link could not be read.
    """
    if vdl_torrent.is_torrent_link(url):
        return _torrent(url)
    logger = _Quiet()
    post_url, item = vdl_photos.split_item(vdl_photos.fix_link(url))     # (3.1.1)
    try:
        try:
            info, _ = core._read_post(_opts(logger), post_url)
        except yt_dlp.utils.DownloadError as e:
            if not vdl_photos.NO_VIDEO_RE.search(str(e)):
                raise
            # a post without a video: read it again for its picture(s)
            logger.last_error = None
            info, _ = core._read_post(dict(_opts(logger), ignore_no_formats_error=True), post_url)
        if item and info:
            info = vdl_photos.add_photo_format(vdl_photos.pick_item(info, item) or {})
    except Exception as e:
        msg = getattr(logger, "last_error", None) or str(e).replace("ERROR: ", "")
        msg = core.unreachable_message(msg) or msg
        return {"kind": "video", "error": msg.split("\n")[0][:300]}
    if not info:
        return {"kind": "video", "error": "no video found at this link"}
    extractor = info.get("extractor_key") or info.get("ie_key") or info.get("extractor")
    base = {"title": info.get("title"), "site": site_name(extractor, url), "extractor": extractor, "uploader": info.get("uploader") or info.get("channel"),
            "thumbnail": pick_thumbnail(info), "video_id": info.get("id")}
    if vdl_photos.is_photo(info):
        photo = info["formats"][0]
        return dict(base, kind="photo", thumbnail=pick_thumbnail(info) or photo["url"],
                    qualities=[{"key": "best", "label": f"Photo ({photo['ext'].upper()})",
                                "size": content_length(photo["url"]), "height": photo.get("height")}])
    items = vdl_photos.item_links(info, post_url)
    if items:                              # a post with several photos / videos: one card each
        entries = [{"url": link, "title": f"{info.get('title') or 'Post'} ({n})",
                    "duration": (e or {}).get("duration"), "thumbnail": pick_thumbnail(e or {}),
                    "video_id": (e or {}).get("id")}
                   for n, (link, e) in enumerate(zip(items, info.get("entries") or []), 1)]
        return dict(base, kind="playlist", entries=entries, qualities=[])
    if info.get("_type") in ("playlist", "multi_video"):
        entries = []
        for entry in info.get("entries") or []:
            if len(entries) >= MAX_PLAYLIST_ENTRIES:
                break
            if not entry:
                continue
            link = entry.get("webpage_url") or entry.get("url")
            if entry.get("ie_key") == "Youtube" and entry.get("id") and not str(link).startswith("http"):
                link = f"https://www.youtube.com/watch?v={entry['id']}"
            if link:
                entries.append({"url": link, "title": entry.get("title"), "duration": entry.get("duration"),
                                "thumbnail": pick_thumbnail(entry), "video_id": entry.get("id")})
        return dict(base, kind="playlist", entries=entries, qualities=[])
    formats = info.get("formats") or ([info] if info.get("url") else [])
    for f in formats:
        if f.get("url"):
            f.setdefault("protocol", determine_protocol(f))
            f.setdefault("ext", determine_ext(f["url"]))
    core.make_format_ids_unique(formats)
    if len(formats) == 1 and not (formats[0].get("filesize") or formats[0].get("filesize_approx")) \
            and formats[0].get("protocol") in ("http", "https"):
        formats[0]["filesize"] = content_length(formats[0]["url"])      # direct file: ask the server
    duration = info.get("duration")
    live = info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming")
    return dict(base, kind="live" if live else "video", duration=duration,
                qualities=[] if live else qualities(formats, duration),
                subtitles=vdl_subtitles.source_tracks(info))
