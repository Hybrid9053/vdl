"""
vdl_live_player.py - playing a Live TV channel.

Android: VDL's own player screen (VdlPlayerActivity, Media3 with HLS) in live
mode: no saved position, no seeking back into a download, the live edge.
Desktop: VDL has no desktop player of its own (as for downloads, vdl_player.py),
so the stream opens in a media player that can play live streams - mpv, VLC,
Celluloid or ffplay - when one is installed.

Only channels from vdl_live (owner-approved, class "A", https, never YouTube)
and the user's own sources reach this module; the address is checked again here.
On a computer the stream is first asked for (check_stream, a few KB) so that a
refused, missing or unreachable channel gets a clear message in VDL instead of
an error inside another program. Android's player screen explains its own errors.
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


CHECK_TIMEOUT = 10


def check_stream(url, timeout=CHECK_TIMEOUT):
    """'' when the stream answers like a stream (or can't be judged), else what to tell the user.
    Blocks: call it off Kivy's thread."""
    import urllib.error
    import urllib.request
    context = None
    if url.startswith("https://"):
        try:
            import vdl_core
            context = vdl_core.ssl_context()
        except Exception:
            context = None
    request = urllib.request.Request(url, headers={"User-Agent": "VDL (Live TV)"})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            kind = (response.headers.get("Content-Type") or "").lower()
            head = response.read(4096)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 451):
            return tr("The broadcaster refused this stream. It may only play in some countries, "
                      "or need a subscription.")
        if e.code in (404, 410):
            return tr("This channel's stream address no longer works.")
        return tr("This channel is not available right now (HTTP {code}). Try again later.", code=e.code)
    except (TimeoutError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason):
            return tr("The channel didn't answer. Try again later.")
        return tr("VDL couldn't reach this channel. Check your internet connection and try again.")
    text = head.lstrip(b"\xef\xbb\xbf \r\n\t")[:200].lower()
    if "text/html" in kind or text.startswith((b"<!doctype html", b"<html")):
        return tr("This address is a web page, not a video stream.")
    return ""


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
        return False, tr("Android plays only secure (https://) streams. This channel's address "
                         "starts with http://.")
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
