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
                  share_uri=None):
    """
    Everything the player screen needs, as plain strings (also what tests check).
    subtitles: [{"path", "language", "label"}]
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


def read_hand_backs(folder):
    """
    The player's hand-back files, oldest first, each read once (deleted after
    reading). Broken files are dropped. -> [{"item_id", "position_ms",
    "duration_ms", "subtitle", "error"}]
    """
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
    except OSError:
        return []
    paths = sorted((os.path.join(folder, n) for n in names), key=lambda p: os.path.getmtime(p))
    out = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            out.append({"item_id": int(data["key"]),
                        "position_ms": max(0, int(data.get("position_ms") or 0)),
                        "duration_ms": int(data["duration_ms"]) if int(data.get("duration_ms") or -1) > 0 else None,
                        "subtitle": data.get("subtitle") or None,
                        "error": data.get("error") or None})
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    return out


def apply_hand_backs(store, folder):
    """Save positions from the player into the history. Returns how many were saved."""
    saved = 0
    for hb in read_hand_backs(folder):
        if hb["error"] and not hb["position_ms"]:
            continue                       # never started: keep the old position
        if store.save_playback(hb["item_id"], hb["position_ms"], hb["duration_ms"],
                               subtitle=hb["subtitle"]) is not None:
            saved += 1
    return saved
