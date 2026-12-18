"""
Photos from social posts (VDL 3.1.1).

yt-dlp reads posts for their videos only: a Pinterest photo pin, an Instagram
photo post, a photo tweet or a Reddit gallery ends in "no video". The picture
is still in what yt-dlp read (or in the post data), so VDL adds the full-size
picture as the post's only "format": the normal download path then saves it
like any other file.

A post with several pictures / videos becomes one card per item: the post link
plus "#vdl-item=N" (VDL's own marker, removed before the post is read).

Kivy-free; tests in tests/test_photos.py.
"""

import html
import re
import urllib.parse

# Sites whose posts can be photos (yt-dlp extractor keys)
PHOTO_SITES = {"Pinterest", "Instagram", "Twitter", "Reddit"}
IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "avif", "bmp"}
_COMMON = {"jpg", "jpeg", "png", "webp", "gif"}          # open everywhere (HEIC does not)
PHOTO_FORMAT_ID = "photo"
# yt-dlp's "this post has no video" errors (Pinterest, Instagram, X, Reddit)
NO_VIDEO_RE = re.compile(r"no video formats found|there is no video in this post"
                         r"|no video could be found in this tweet|no media found", re.I)
ITEM_MARK = "#vdl-item="
_ITEM_RE = re.compile(r"#vdl-item=(\d+)$")
_PIN_DASHES = re.compile(r"(pinterest\.[a-z.]+/pin/)--(\d+)", re.I)
_X_PHOTO = re.compile(r"^(https?://(?:[\w-]+\.)?(?:x|twitter)\.com/[^/]+/status/\d+)/photo/(\d+)(?:[/?#].*)?$", re.I)


def photo_ext(url):
    """File extension of a picture link ('jpg' when it can't be told)."""
    parts = urllib.parse.urlsplit(url or "")
    fmt = urllib.parse.parse_qs(parts.query).get("format")
    ext = (fmt[0] if fmt else parts.path.rsplit("/", 1)[-1].rpartition(".")[2]).lower()
    if ext == "jpeg":
        return "jpg"
    return ext if ext in IMAGE_EXTS else "jpg"


def best_photo(thumbnails):
    """The full-size picture among yt-dlp's thumbnails: the largest JPEG/PNG/
    WebP/GIF (HEIC only when there is nothing else). yt-dlp lists them worst
    first, so among equal (or unknown) sizes the later one wins."""
    usable = [t for t in (thumbnails or []) if isinstance(t, dict) and t.get("url")]
    common = [t for t in usable if photo_ext(t["url"]) in _COMMON]
    pool = common or usable
    if not pool:
        return None
    return max(enumerate(pool),
               key=lambda it: ((it[1].get("width") or 0) * (it[1].get("height") or 0), it[0]))[1]


def is_photo(info):
    formats = (info or {}).get("formats") or []
    return len(formats) == 1 and formats[0].get("format_id") == PHOTO_FORMAT_ID


def _site(info):
    return info.get("extractor_key") or info.get("ie_key") or ""


def without_video(info):
    """A post of a photo site with nothing to download (yet): no formats, no link."""
    return (isinstance(info, dict) and not info.get("_type") and not info.get("formats")
            and not info.get("url") and _site(info) in PHOTO_SITES)


def add_photo_format(info):
    """A post from a photo site with no video -> the same info with its picture
    as the only format. Anything else is returned unchanged (same object)."""
    if not isinstance(info, dict) or info.get("_type") or info.get("formats") or info.get("url"):
        return info
    if _site(info) not in PHOTO_SITES:
        return info
    pic = best_photo(info.get("thumbnails"))
    if not pic:
        return info
    fmt = {"format_id": PHOTO_FORMAT_ID, "url": pic["url"], "ext": photo_ext(pic["url"]),
           "vcodec": "none", "acodec": "none", "protocol": "https",
           "width": pic.get("width"), "height": pic.get("height")}
    headers = pic.get("http_headers") or info.get("http_headers")
    if headers:
        fmt["http_headers"] = dict(headers)
    out = dict(info, formats=[fmt])
    title = str(info.get("title") or "")
    if title.startswith("Video by "):                    # yt-dlp's Instagram title
        out["title"] = "Photo by " + title[len("Video by "):]
    elif not title.strip():                              # (else yt-dlp says "Pinterest video #id")
        out["title"] = f"{_site(info)} photo {info.get('id') or ''}".strip()
    return out


# ----------------------------------------------------------------- several items in one post
def item_links(info, url):
    """Cards for a post whose items have no link of their own (Instagram
    carousel, several photos in a tweet, a Reddit gallery)."""
    entries = [e for e in ((info or {}).get("entries") or []) if e]
    if not entries or any(e.get("url") or e.get("webpage_url") for e in entries):
        return []
    base = split_item(url)[0]
    return [f"{base}{ITEM_MARK}{n}" for n in range(1, len(entries) + 1)]


def split_item(url):
    """(post link, item number or None)."""
    m = _ITEM_RE.search(url or "")
    if not m:
        return url, None
    n = int(m.group(1))
    return url[:m.start()], (n if n > 0 else None)


def pick_item(info, n):
    """Item n (1-based) of a post; a single-item post is its own item 1."""
    if not info.get("_type"):
        return info if n == 1 else None
    entries = [e for e in (info.get("entries") or []) if e]
    if not 1 <= n <= len(entries):
        return None
    entry = dict(entries[n - 1])
    for key in ("extractor_key", "extractor", "http_headers", "uploader", "channel"):
        if info.get(key) and not entry.get(key):
            entry[key] = info[key]
    return entry


def fix_link(url):
    """Links yt-dlp misreads: Pinterest '/pin/--<id>' and X '.../photo/N'."""
    if not url:
        return url
    url = _PIN_DASHES.sub(r"\1\2", url)
    m = _X_PHOTO.match(url)
    if m:
        return f"{m.group(1)}{ITEM_MARK}{m.group(2)}"
    return url


# ----------------------------------------------------------------- X and Reddit
def x_photos(status):
    """Original-size photos of a tweet (yt-dlp's tweet data, any of its APIs)."""
    out = []
    media = (((status or {}).get("extended_entities") or {}).get("media")) or []
    for m in media:
        if not isinstance(m, dict) or m.get("type") != "photo":
            continue
        src = m.get("media_url_https") or m.get("media_url")
        if not src:
            continue
        size = m.get("original_info") or {}
        out.append({"url": f"{src}?name=orig", "width": size.get("width"), "height": size.get("height")})
    return out


def reddit_gallery(post):
    """Pictures of a Reddit gallery post (its JSON data), in gallery order."""
    meta = (post or {}).get("media_metadata") or {}
    order = [i.get("media_id") for i in (((post or {}).get("gallery_data") or {}).get("items") or [])
             if isinstance(i, dict)] or list(meta)
    out = []
    for media_id in order:
        m = meta.get(media_id) or {}
        src = (m.get("s") or {}).get("u") or (m.get("s") or {}).get("gif")
        if m.get("e") != "Image" or not src:
            continue
        out.append({"url": html.unescape(src), "width": m["s"].get("x"), "height": m["s"].get("y")})
    return out


def with_pictures(info, pictures):
    """The post with these pictures: one picture -> a photo; several -> a post of photos."""
    if not pictures:
        return info
    if len(pictures) == 1:
        return add_photo_format(dict(info, thumbnails=[pictures[0]], formats=[]))
    entries = []
    for n, pic in enumerate(pictures, 1):
        entry = dict(info, id=f"{info.get('id')}-{n}", thumbnails=[pic], formats=[])
        entry["title"] = f"{info.get('title') or 'Photo'} ({n})"
        entries.append(add_photo_format(entry))
    out = {k: v for k, v in info.items() if k not in ("formats", "thumbnails")}
    return dict(out, _type="playlist", entries=entries)


def with_x_photos(info, status):
    return with_pictures(info, x_photos(status))
