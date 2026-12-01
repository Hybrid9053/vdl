"""
vdl_legacy.py - finding downloads made before VDL kept a history (v2.7).

VDL 2.5 and older saved files without remembering them. This looks in the
download folder for files the history does not know yet, so the user can
add them to the Library once. Files are only read (name, size, date) -
never moved, renamed or deleted. Running it again adds nothing twice.
"""

import os
import re

VIDEO_EXTS = {"mp4", "mkv", "webm", "mov", "avi", "flv", "m4v", "3gp", "ts", "wmv", "mpg", "mpeg"}
AUDIO_EXTS = {"mp3", "m4a", "aac", "opus", "ogg", "oga", "flac", "wav", "wma", "weba"}
# not downloads: unfinished pieces, VDL's own lists, subtitles/pictures next to videos
SKIP_EXTS = {"part", "ytdl", "aria2", "tmp", "temp", "crdownload", "srt", "vtt", "ass", "ssa", "ttml",
             "jpg", "jpeg", "png", "webp", "json", "txt", "torrent", "db", "log"}
_ID = re.compile(r"\s*\[([A-Za-z0-9_-]{3,40})\]$")
_PART = re.compile(r"\.part(-[^.]+)?(\.|$)|\.f\d+\.\w+$|\.temp\.\w+$")
SITE_NAMES = {"youtube": "Youtube", "tiktok": "TikTok", "instagram": "Instagram", "facebook": "Facebook",
              "twitter": "Twitter", "vimeo": "Vimeo", "dailymotion": "Dailymotion", "soundcloud": "Soundcloud"}


def read_archive(path):
    """VDL's "already downloaded" list ("youtube abc123" per line) -> {video id: site}."""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) == 2:
                    site = parts[0].lower()
                    out[parts[1]] = SITE_NAMES.get(site, site[:1].upper() + site[1:])
    except OSError:
        pass
    return out


def _entry(path, name, is_dir, archive):
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    ext = ext.lstrip(".").lower()
    match = _ID.search(stem)
    video_id = match.group(1) if match else None
    title = _ID.sub("", stem).strip() or stem
    site = archive.get(video_id) if video_id else None
    if is_dir:
        kind, category = "torrent", "Torrents"
        size = 0
        for folder, _, files in os.walk(path):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(folder, f))
                except OSError:
                    pass
    else:
        kind, category = (("video", "Video") if ext in VIDEO_EXTS else
                          ("audio", "Audio") if ext in AUDIO_EXTS else ("file", "Files"))
        size = os.path.getsize(path)
    return {"path": os.path.abspath(path), "title": title, "size": size,
            "mtime": os.path.getmtime(path), "category": category, "kind": kind,
            "site": site, "source_key": f"{site}:{video_id}" if site and video_id else None}


def discover(folder, known_paths=(), archive_path=None, limit=5000):
    """
    Older downloads in `folder` (its files, and each sub-folder as one
    download, e.g. a torrent) that are not in `known_paths`. Newest first.
    """
    known = {os.path.abspath(p) for p in known_paths}
    archive = read_archive(archive_path) if archive_path else {}
    found = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        if name.startswith(".") or len(found) >= limit:
            continue
        path = os.path.join(folder, name)
        if os.path.abspath(path) in known:
            continue
        try:
            if os.path.isdir(path):
                if not any(not n.startswith(".") for n in os.listdir(path)):
                    continue                          # empty folder
                found.append(_entry(path, name, True, archive))
            elif os.path.isfile(path):
                ext = os.path.splitext(name)[1].lstrip(".").lower()
                if ext in SKIP_EXTS or _PART.search(name) or os.path.getsize(path) == 0:
                    continue
                found.append(_entry(path, name, False, archive))
        except OSError:
            continue
    found.sort(key=lambda e: e["mtime"], reverse=True)
    return found


def summary(entries):
    """'12 videos, 3 audio files and 1 other download'."""
    counts = {"Video": 0, "Audio": 0}
    other = 0
    for e in entries:
        if e["category"] in counts:
            counts[e["category"]] += 1
        else:
            other += 1
    parts = []
    if counts["Video"]:
        parts.append(f"{counts['Video']} video{'s' if counts['Video'] != 1 else ''}")
    if counts["Audio"]:
        parts.append(f"{counts['Audio']} audio file{'s' if counts['Audio'] != 1 else ''}")
    if other:
        parts.append(f"{other} other download{'s' if other != 1 else ''}")
    return " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else (parts[0] if parts else "")
