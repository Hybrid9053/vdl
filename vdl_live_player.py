"""
vdl_live_player.py - playing a Live TV channel.

Android: VDL's own player screen (VdlPlayerActivity, Media3 with HLS) in live
mode: no saved position, no seeking back into a download, the live edge.
Desktop: VDL has no desktop player of its own (as for downloads, vdl_player.py),
so the stream opens in a media player that can play live streams - mpv, VLC,
Celluloid or ffplay - when one is installed.

Only channels from vdl_live (owner-approved, class "A", https, never YouTube)
reach this module; the stream address is checked again here anyway.
"""

import os
import shutil
import subprocess
import sys
from urllib.parse import urlparse

from vdl_i18n import tr

IS_ANDROID = hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ
PLAYER_CLASS = "org.vdlapp.vdl.VdlPlayerActivity"

# desktop players that play HLS live streams, best first: (program, extra arguments)
DESKTOP_PLAYERS = (
    ("mpv", ["--force-window=immediate"]),
    ("vlc", ["--no-video-title-show"]),
    ("celluloid", []),
    ("ffplay", ["-autoexit"]),
)


def live_extras(channel):
    """What the Android player screen needs, as plain strings (also what tests check)."""
    return {
        "uri": channel.stream,
        "key": "live:" + channel.id,       # not a download: the player saves no position for it
        "title": channel.name,
        "live": "1",
        "start_ms": "0",
        "subs": "", "sub_langs": "", "sub_labels": "", "lang": "", "subtitle": "",
        "share_uri": "", "artwork": "",
    }


def desktop_command(channel, which=shutil.which):
    """The command that plays the channel on this computer, or None (no player found)."""
    for program, args in DESKTOP_PLAYERS:
        path = which(program)
        if path:
            title = ["--title=" + channel.name] if program in ("mpv",) else []
            if program == "vlc":
                title = ["--meta-title=" + channel.name]
            if program == "ffplay":
                title = ["-window_title", channel.name]
            return [path] + args + title + [channel.stream]
    return None


def _safe_stream(url):
    """https for VDL's catalogue; the user's own sources may also be http."""
    p = urlparse(url or "")
    return p.scheme in ("https", "http") and bool(p.hostname) and not any(c.isspace() for c in url)


def play(channel):
    """Start playing. (True, "") or (False, what to tell the user)."""
    if not _safe_stream(channel.stream) or (not getattr(channel, "mine", False)
                                            and not channel.stream.startswith("https://")):
        return False, tr("This channel can't be played.")
    if IS_ANDROID and channel.stream.startswith("http://"):
        return False, tr("Android plays only secure streams (https://), and this channel's address "
                         "starts with http://. Ask the provider for an https:// address.")
    if IS_ANDROID:
        try:
            from jnius import autoclass
            import vdl_files
            activity = vdl_files._activity()
            extras = autoclass("android.os.Bundle")()
            for name, value in live_extras(channel).items():
                extras.putString(name, value)
            intent = autoclass("android.content.Intent")()
            intent.setClassName(activity.getPackageName(), PLAYER_CLASS)
            intent.putExtras(extras)
            activity.startActivity(intent)
            return True, ""
        except Exception as e:
            print("VDL: could not open the live player:", repr(e))
            return False, tr("Could not open the player.")
    command = desktop_command(channel)
    if command is None:
        return False, tr("To watch Live TV on this computer, install VLC or mpv.")
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True, ""
    except OSError as e:
        print("VDL: could not start the player:", repr(e))
        return False, tr("Could not open the player.")
