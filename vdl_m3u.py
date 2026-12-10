"""
vdl_m3u.py - reading the user's own playlists (M3U / M3U8) for Live TV > My Sources.
Kivy-free.

Accepted:
  * channel lists: #EXTM3U + #EXTINF lines (tvg-id, tvg-name, tvg-logo,
    group-title, tvg-country, tvg-language; #EXTGRP), one address per entry;
  * a single HLS stream (#EXT-X-... tags): the address itself is the channel.
Refused or skipped, with a reason: anything that is not http(s) (file:, rtmp:,
udp:, javascript: ...), YouTube (never in Live TV), oversized files, too many
entries. Nothing here is fetched or played.
"""

import re
from urllib.parse import urlparse

MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 5000
MAX_TEXT = 200
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com", "googlevideo.com", "ytimg.com")

_ATTR = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')
_HEADER_EPG = ("url-tvg", "x-tvg-url", "tvg-url")


class PlaylistError(ValueError):
    """The text is not a playlist VDL can use (the message says why, for the user)."""


def _clean(text, limit=MAX_TEXT):
    text = "".join(ch for ch in str(text or "") if ch.isprintable()).strip()
    return text[:limit]


def is_youtube(url):
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def stream_problem(url):
    """None when `url` may be a Live TV stream address, else the reason."""
    try:
        p = urlparse(url or "")
    except ValueError:
        return "not a web address"
    if p.scheme not in ("http", "https") or not p.hostname:
        return "only http:// and https:// addresses can be played"
    if any(ch.isspace() for ch in url) or len(url) > 2048:
        return "not a web address"
    if is_youtube(url):
        return "YouTube is not part of Live TV"
    return None


def decode(data):
    """Bytes of a playlist file -> text (UTF-8, else Latin-1); too big -> PlaylistError."""
    if len(data) > MAX_BYTES:
        raise PlaylistError("This playlist is too large (more than 8 MB).")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data[:4096]:
        raise PlaylistError("This file is not a playlist.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def parse(text, address=""):
    """
    Playlist text -> {"kind": "list"|"stream", "channels": [...], "epg": [urls],
    "skipped": [(name, reason)]}. Each channel: {"name", "url", "tvg_id", "logo",
    "group", "country", "language"}. `address`: where the text came from (needed
    when the text is a single stream). Raises PlaylistError when nothing usable.
    """
    if not isinstance(text, str):
        raise PlaylistError("This file is not a playlist.")
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    if any(line.startswith("#EXT-X-") for line in lines[:200]):
        if not address:
            raise PlaylistError("This is a single stream, not a channel list. Add it by its web address.")
        problem = stream_problem(address)
        if problem:
            raise PlaylistError(f"This stream can't be added: {problem}.")
        name = stream_name(address)
        return {"kind": "stream", "channels": [_entry(name, address, {})], "epg": [], "skipped": []}

    tagged = any(line.startswith(("#EXTM3U", "#EXTINF")) for line in lines)
    if not tagged and any(line and not line.startswith("#") and "://" not in line for line in lines):
        raise PlaylistError("This is not a channel list (no #EXTINF entries).")    # e.g. a web page

    epg, channels, skipped = [], [], []
    info, group, seen = None, "", set()
    for line in lines:
        if not line:
            continue
        if line.startswith("#EXTM3U"):
            attrs = dict(_ATTR.findall(line))
            for key in _HEADER_EPG:
                for url in attrs.get(key, "").split(","):
                    url = url.strip()
                    if url and stream_problem(url) is None and url not in epg:
                        epg.append(url)
        elif line.startswith("#EXTINF"):
            head, _, title = line.partition(",")
            info = {"attrs": dict(_ATTR.findall(head)), "title": title}
        elif line.startswith("#EXTGRP:"):
            group = _clean(line[8:])
        elif line.startswith("#"):
            continue                                  # #EXTVLCOPT, comments, ...
        else:
            attrs = info["attrs"] if info else {}
            name = _clean((info or {}).get("title") or attrs.get("tvg-name") or line.rsplit("/", 1)[-1])
            problem = stream_problem(line)
            if problem:
                skipped.append((name or line[:60], problem))
            elif line in seen:
                skipped.append((name, "listed twice"))
            elif len(channels) >= MAX_ENTRIES:
                skipped.append((name, f"more than {MAX_ENTRIES} channels"))
            else:
                seen.add(line)
                channels.append(_entry(name or "Channel", line, attrs, group))
            info, group = None, ""
    if not channels:
        if skipped:
            raise PlaylistError("None of this playlist's channels can be played in VDL "
                                f"({skipped[0][1]}).")
        raise PlaylistError("This is not a channel list (no #EXTINF entries).")
    return {"kind": "list", "channels": channels, "epg": epg, "skipped": skipped}


_GENERIC = {"", "index", "playlist", "master", "live", "stream", "chunklist", "manifest", "main", "mono"}


def stream_name(address):
    """A readable name for a single stream: its file name, unless that says nothing
    ('index.m3u8', '.m3u8', ...), then the site's name."""
    p = urlparse(address)
    base = p.path.rstrip("/").rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    if stem.lower() in _GENERIC or not re.search(r"[A-Za-z]", stem):
        return _clean(p.hostname or "") or "Stream"
    return _clean(stem)


def _entry(name, url, attrs, group=""):
    logo = attrs.get("tvg-logo", "")
    return {"name": _clean(name) or "Channel", "url": url,
            "tvg_id": _clean(attrs.get("tvg-id", ""), 120),
            "logo": logo if logo.startswith("https://") and not is_youtube(logo) else "",
            "group": _clean(attrs.get("group-title", "") or group, 80),
            "country": _clean(attrs.get("tvg-country", ""), 40),
            "language": _clean(attrs.get("tvg-language", ""), 60)}
