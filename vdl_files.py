"""
vdl_files.py - open, share and show downloaded files (Library).

Android does not allow handing file:// paths to other apps (Android 7+), so
VDL looks the file up in the system's media index (MediaStore) and passes its
content:// address, with read permission granted to the chosen app only.
Desktop: the system's default app (xdg-open / open / startfile).
"""

import mimetypes
import os
import subprocess
import sys

IS_ANDROID = hasattr(sys, "getandroidapilevel")

_EXTRA_TYPES = {".mkv": "video/x-matroska", ".webm": "video/webm", ".m4a": "audio/mp4",
                ".opus": "audio/ogg", ".flac": "audio/flac", ".torrent": "application/x-bittorrent"}


def main_file(path):
    """The file to open for a download: the path itself, or the largest file of a folder (torrents)."""
    if not path or not os.path.isdir(path):
        return path
    best, best_size = None, -1
    for folder, _dirs, files in os.walk(path):
        for name in files:
            if name.endswith((".aria2", ".part")):
                continue
            full = os.path.join(folder, name)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size > best_size:
                best, best_size = full, size
    return best


def mime_type(path):
    ext = os.path.splitext(path or "")[1].lower()
    return _EXTRA_TYPES.get(ext) or mimetypes.guess_type(path or "")[0] or "*/*"


class FileProblem(Exception):
    """A user-readable reason why a file could not be opened/shared."""


def _existing(path):
    target = main_file(path)
    if not target or not os.path.exists(target):
        raise FileProblem("The file was deleted or moved")
    return target


# ----------------------------------------------------------------- desktop
def _desktop_open(target):
    if sys.platform.startswith("win"):
        os.startfile(target)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def show_in_folder(path):
    """Desktop: open the folder that contains the download."""
    target = path if os.path.isdir(path or "") else os.path.dirname(path or "")
    if not target or not os.path.isdir(target):
        raise FileProblem("The folder no longer exists")
    _desktop_open(target)


# ----------------------------------------------------------------- android
def _activity():
    from jnius import autoclass
    return autoclass("org.kivy.android.PythonActivity").mActivity


def content_uri(path, activity=None):
    """content:// address of a file in the media index, or None if it isn't indexed (yet)."""
    from jnius import autoclass
    activity = activity or _activity()
    files = autoclass("android.provider.MediaStore$Files").getContentUri("external")
    cursor = activity.getContentResolver().query(files, ["_id", "media_type"], "_data=?", [path], None)
    if cursor is None:
        return None
    try:
        if not cursor.moveToFirst():
            return None
        item_id, media_type = cursor.getLong(0), cursor.getInt(1)
    finally:
        cursor.close()
    # The video/audio/image collections give other apps the real file name and a
    # preview (the generic "files" address shows only a number in the share sheet).
    collection = {1: "android.provider.MediaStore$Images$Media",
                  2: "android.provider.MediaStore$Audio$Media",
                  3: "android.provider.MediaStore$Video$Media"}.get(media_type)
    base = autoclass(collection).EXTERNAL_CONTENT_URI if collection else files
    return autoclass("android.content.ContentUris").withAppendedId(base, item_id)


def _android_intent(target, share):
    from jnius import autoclass, cast
    activity = _activity()
    uri = content_uri(target, activity)
    if uri is None:
        try:                               # index it now; usually ready on the next tap
            import vdl_core
            vdl_core._android_scan_file(target)
        except Exception:
            pass
        raise FileProblem("Android is still indexing this file - try again in a moment")
    Intent = autoclass("android.content.Intent")
    mime = mime_type(target)
    if share:
        intent = Intent(Intent.ACTION_SEND)
        intent.setType(mime)
        intent.putExtra(Intent.EXTRA_STREAM, cast("android.os.Parcelable", uri))
        title = "Share"
    else:
        intent = Intent(Intent.ACTION_VIEW)
        intent.setDataAndType(uri, mime)
        title = "Open with"
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    label = cast("java.lang.CharSequence", autoclass("java.lang.String")(title))
    chooser = Intent.createChooser(intent, label)      # started from VDL's own screen
    try:
        activity.startActivity(chooser)
    except Exception:
        raise FileProblem("No app on this phone can open this kind of file")


# ----------------------------------------------------------------- public
def open_file(path):
    """Open a download with the default / chosen app. Raises FileProblem with a reason."""
    target = _existing(path)
    if IS_ANDROID:
        _android_intent(target, share=False)
    else:
        _desktop_open(target)


def share_file(path):
    """Android share sheet for a download. Raises FileProblem with a reason."""
    target = _existing(path)
    if not IS_ANDROID:
        raise FileProblem("Sharing is available on Android")
    _android_intent(target, share=True)


# ----------------------------------------------------------------- picking a file (v2.7)
PICK_REQUEST = 7301


def pick_file(on_picked, mime="*/*"):
    """
    Android: let the user pick one file with the system picker. VDL copies it
    into its own cache (the picker grants only temporary access) and calls
    on_picked(path, display_name) on the main thread; nothing when cancelled.
    """
    from android import activity as android_activity
    from jnius import autoclass
    from kivy.clock import Clock
    Intent = autoclass("android.content.Intent")
    act = _activity()

    def result(request, code, data):
        if request != PICK_REQUEST:
            return
        android_activity.unbind(on_activity_result=result)
        if code != -1 or data is None or data.getData() is None:         # RESULT_OK = -1
            return
        try:
            path, name = _copy_picked(act, data.getData())
        except Exception as e:
            print("VDL: could not read the picked file:", e)
            path, name = None, None
        Clock.schedule_once(lambda dt: on_picked(path, name), 0)

    android_activity.bind(on_activity_result=result)
    intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType(mime)
    act.startActivityForResult(intent, PICK_REQUEST)


def _copy_picked(act, uri, limit=20 * 1024 * 1024):
    resolver = act.getContentResolver()
    name = "picked"
    cursor = resolver.query(uri, ["_display_name"], None, None, None)
    if cursor is not None:
        try:
            if cursor.moveToFirst() and cursor.getString(0):
                name = cursor.getString(0)
        finally:
            cursor.close()
    name = os.path.basename(name.replace("\\", "/")) or "picked"
    pfd = resolver.openFileDescriptor(uri, "r")
    folder = os.path.join(str(act.getFilesDir().getAbsolutePath()), "picked")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, name)
    with os.fdopen(pfd.detachFd(), "rb") as src, open(dest, "wb") as out:
        copied = 0
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            copied += len(chunk)
            if copied > limit:
                raise ValueError("file too large")
            out.write(chunk)
    return dest, name
