"""
vdl_legacy.py - finding downloads that are not in the Library (v2.7).

VDL 2.5 and older saved files without remembering them. This looks in VDL's
download folder(s) for files the history does not know, so the user can add
them to the Library. Files are only read (name, size, date) - never moved,
renamed or deleted. Running it again adds nothing twice, and files removed
from the Library on purpose (recorded since 2.7.0) are never offered again.

Android 11+: an app can only read its own files in shared folders. Files saved
by an earlier installation of VDL may be listed but unreadable, or not listed
at all - scan() reports what it could not read instead of finding "nothing".
"""

import os
import re

BACKUP_FOLDER = "VDL backups"      # = vdl_backup.BACKUP_FOLDER (Library backups, not downloads)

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


class Scan:
    """What scan() saw: found = addable downloads (newest first); unreadable =
    downloads listed but not readable; failed = folders that could not be read."""

    def __init__(self):
        self.found, self.unreadable, self.failed = [], [], []

    @property
    def complete(self):
        """True when every folder and file could be checked."""
        return not self.unreadable and not self.failed


def _readable(path):
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            with open(path, "rb"):
                pass
        return True
    except OSError:
        return False


def scan(folders, known_paths=(), removed_paths=(), archive_path=None, limit=5000):
    """
    Downloads in `folders` (their files, and each sub-folder as one download,
    e.g. a torrent) that are neither in the Library (`known_paths`) nor
    removed on purpose (`removed_paths`). Missing folders are skipped.
    """
    result = Scan()
    skip = {os.path.abspath(p) for p in known_paths} | {os.path.abspath(p) for p in removed_paths}
    archive = read_archive(archive_path) if archive_path else {}
    seen = set()
    for folder in folders:
        folder = os.path.abspath(folder)
        if folder in seen or not os.path.isdir(folder):
            continue
        seen.add(folder)
        try:
            names = os.listdir(folder)
        except OSError:
            result.failed.append(folder)
            continue
        for name in names:
            path = os.path.join(folder, name)
            if len(result.found) >= limit or os.path.abspath(path) in skip:
                continue
            entry = _consider(path, name, archive)
            if entry is None:
                continue
            if _readable(path):
                result.found.append(entry)
            else:
                result.unreadable.append(path)
    result.found.sort(key=lambda e: e["mtime"], reverse=True)
    return result


def discover(folder, known_paths=(), archive_path=None, limit=5000, removed_paths=()):
    """Older downloads in one folder, newest first (see scan())."""
    return scan([folder], known_paths, removed_paths, archive_path, limit).found


def _consider(path, name, archive):
    """The Library entry for one folder entry, or None when it isn't a download."""
    if name.startswith("."):
        return None
    try:
        if os.path.isdir(path):
            if name == BACKUP_FOLDER:
                return None                                       # VDL's Library backups (v3.0)
            try:
                if not any(not n.startswith(".") for n in os.listdir(path)):
                    return None                                   # empty folder
            except OSError:
                pass                                              # (reported as unreadable)
            return _entry(path, name, True, archive)
        if os.path.isfile(path):
            ext = os.path.splitext(name)[1].lstrip(".").lower()
            if ext in SKIP_EXTS or _PART.search(name) or os.path.getsize(path) == 0:
                return None
            return _entry(path, name, False, archive)
    except OSError:
        return None
    return None


def outcome(result, state, asked, foreign=None):
    """
    What to do after a scan -> (action, new_state). state is the remembered
    decision: "" (not offered yet), "no-access", "done" or "declined".
    actions: "offer" (show what was found), "explain" (some files can't be
    read), "all-found" (tell the user nothing is missing), "retry-later"
    (the scan failed), None (stay quiet).
    Never reports "all found" when something could not be read, and never
    marks the job done when access failed.
    """
    if result is None:
        return ("retry-later" if asked else None), state
    cannot_read = bool(result.unreadable or result.failed or foreign)
    if result.found:
        return "offer", state
    if cannot_read:
        action = "explain" if asked or state == "" else None
        return action, ("no-access" if state == "" else state)
    return ("all-found" if asked else None), ("done" if state in ("", "no-access") else state)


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
