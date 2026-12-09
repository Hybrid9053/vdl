"""
vdl_player.py - playing downloads (v2.7).

Android: VDL's own player screen (VdlPlayerActivity, Media3) or another app,
according to the user's choice. Desktop: the computer's default player (VDL
has no desktop player of its own; subtitle files saved next to the video
with the same name are picked up by VLC, mpv and most players).

The player screen never touches the database: when it closes it leaves a
small "hand-back" file (position, subtitle choice, error) that VDL reads when
it comes back (read_hand_backs), so playback costs one database write.
"""

import json
import os
import sys

import vdl_files

IS_ANDROID = hasattr(sys, "getandroidapilevel")

PREFERENCES = ("vdl", "ask", "external")          # Play in VDL (default) / Ask every time / Use another app
DEFAULT_PREFERENCE = "vdl"
PLAYABLE = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".3gp", ".ts", ".avi", ".flv",
            ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".oga", ".flac", ".wav", ".weba"}
PLAYER_CLASS = "org.vdlapp.vdl.VdlPlayerActivity"


def can_play_in_vdl(path):
    """True for audio/video files VDL's player is meant for (others open in another app)."""
    target = vdl_files.main_file(path)
    return bool(target) and os.path.splitext(target)[1].lower() in PLAYABLE


def player_extras(item_id, path, title=None, start_ms=0, subtitles=(), lang="", subtitle_choice="",
                  share_uri=None, artwork=""):
    """
    Everything the player screen needs, as plain strings (also what tests check).
    subtitles: [{"path", "language", "label"}]
    artwork: the Library picture, shown for audio (v3.0; "" when there is none)
    """
    subtitles = [s for s in subtitles if s.get("path") and "\n" not in s["path"]]
    return {
        "uri": path,
        "key": str(item_id),
        "title": title or os.path.basename(path),
        "start_ms": str(max(0, int(start_ms or 0))),
        "subs": "\n".join(s["path"] for s in subtitles),
        "sub_langs": "\n".join(s.get("language") or "" for s in subtitles),
        "sub_labels": "\n".join((s.get("label") or "").replace("\n", " ") for s in subtitles),
        "lang": lang or "",
        "subtitle": subtitle_choice or "",
        "share_uri": share_uri or "",
        "artwork": artwork if artwork and "\n" not in artwork and os.path.isfile(artwork) else "",
    }


def play_in_vdl(item_id, path, **kw):
    """Open VDL's player screen (Android). Raises FileProblem when the file is gone."""
    target = vdl_files._existing(path)
    from jnius import autoclass
    activity = vdl_files._activity()
    share = None
    try:
        uri = vdl_files.content_uri(target, activity)
        share = uri.toString() if uri is not None else None
    except Exception:
        pass
    extras = autoclass("android.os.Bundle")()
    for name, value in player_extras(item_id, target, share_uri=share, **kw).items():
        extras.putString(name, value)          # one signature: no pyjnius overload guessing
    intent = autoclass("android.content.Intent")()
    intent.setClassName(activity.getPackageName(), PLAYER_CLASS)
    intent.putExtras(extras)
    activity.startActivity(intent)


def play_elsewhere(path):
    """Another app (Android chooser) / the computer's default player."""
    vdl_files.open_file(path)


# ----------------------------------------------------------------- hand-back
def hand_back_dir(files_dir):
    return os.path.join(files_dir, "playback")


MAX_POSITION_MS = 7 * 24 * 3600 * 1000      # nothing VDL plays is a week long
MAX_TEXT = 64


def _whole_ms(value):
    """A non-negative whole number of milliseconds within reason, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value < 0 or value > MAX_POSITION_MS:          # NaN, negative, absurd
        return None
    return int(value)


def _short_text(value):
    return value if isinstance(value, str) and 0 < len(value) <= MAX_TEXT and value.isprintable() else None


def parse_hand_back(data):
    """
    One hand-back as written by the player -> {"item_id", "position_ms",
    "duration_ms", "subtitle", "error"}, or None when it can't be used. Each
    field is checked on its own: a bad subtitle value doesn't cost the position.
    """
    if not isinstance(data, dict):
        return None
    key = data.get("key")
    if isinstance(key, bool) or not isinstance(key, (str, int)) or not str(key).isdigit():
        return None
    duration = data.get("duration_ms")
    duration = _whole_ms(duration) if duration not in (None, -1) else None
    duration = duration or None                                        # 0 = unknown
    position = _whole_ms(data.get("position_ms", 0))
    if position is None or (duration and position > duration + 60000):
        return None                                                    # unreasonable position
    return {"item_id": int(key), "position_ms": position, "duration_ms": duration,
            "subtitle": _short_text(data.get("subtitle")), "error": _short_text(data.get("error"))}


def _hand_back_files(folder):
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
    except OSError:
        return []
    out = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            out.append((os.path.getmtime(path), path))
        except OSError:
            pass                                                       # gone meanwhile
    return [p for _, p in sorted(out)]


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def read_hand_backs(folder):
    """The usable hand-backs, oldest first: [(path, hand_back)] (files are not removed)."""
    out = []
    for path in _hand_back_files(folder):
        try:
            with open(path, encoding="utf-8") as fh:
                hb = parse_hand_back(json.load(fh))
        except (OSError, ValueError):
            hb = None
        if hb is not None:
            out.append((path, hb))
    return out


def apply_hand_backs(store, folder):
    """
    Save positions from the player into the history, oldest first (so the
    newest wins). A file is removed only after it was handled: unusable files
    are dropped, a file whose save failed stays for the next try - and one
    bad file never stops the others. Returns how many were saved.
    """
    saved = 0
    for path in _hand_back_files(folder):
        try:
            with open(path, encoding="utf-8") as fh:
                hb = parse_hand_back(json.load(fh))
        except OSError:
            continue                                   # can't read it now: try again later
        except ValueError:
            hb = None
        if hb is None:
            _remove(path)                              # broken or foreign: never usable
            continue
        if hb["error"] and not hb["position_ms"]:
            _remove(path)                              # never started: keep the old position
            continue
        try:
            if store.save_playback(hb["item_id"], hb["position_ms"], hb["duration_ms"],
                                   subtitle=hb["subtitle"]) is not None:
                saved += 1
        except Exception as e:
            print("VDL: could not save a playback position (kept for later):", repr(e))
            continue
        _remove(path)
    return saved
