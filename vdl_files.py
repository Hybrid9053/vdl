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
PICK_LIMIT = 20 * 1024 * 1024          # (subtitle files are checked again: 5 MB)
PICK_KEEP_SECONDS = 24 * 3600          # leftover copies older than this are removed


def picked_dir(files_dir):
    return os.path.join(files_dir, "picked")


def safe_picked_name(name):
    """
    A plain file name from what the picker reports, or None when there is no
    usable one (empty, "." / "..", only dots or spaces). Never a path.
    """
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = "".join(c for c in name if c >= " " and c not in '<>:"|?*')
    if not name or not name.strip(". "):
        return None
    return name[:150]


def prune_picked(folder, now=None, keep=PICK_KEEP_SECONDS):
    """Remove VDL's old temporary copies (a cancelled pick never leaves them for long)."""
    import shutil
    import time
    now = now or time.time()
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > keep:
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        except OSError:
            pass


def discard_picked(path, files_dir=None):
    """Delete VDL's temporary copy of a picked file - only inside VDL's own picked/ folder."""
    if not path:
        return
    try:
        if files_dir is None:
            if not IS_ANDROID:
                return
            files_dir = str(_activity().getFilesDir().getAbsolutePath())
        base = os.path.realpath(picked_dir(files_dir))
        real = os.path.realpath(path)
        if os.path.commonpath([base, real]) != base or real == base:
            return
        os.remove(real)
        parent = os.path.dirname(real)
        if parent != base:
            os.rmdir(parent)                       # its own one-file folder
    except (OSError, ValueError):
        pass


def pick_file(on_picked, mime="*/*", limit=PICK_LIMIT, too_large=None):
    """
    Android: let the user pick one file with the system picker. VDL copies it
    into its own folder (the picker grants only temporary access) and calls
    on_picked(path, display_name, problem) on the main thread - problem is a
    short reason when the file could not be used; nothing when cancelled.
    limit / too_large: the largest file accepted and the reason given for a
    larger one (default: subtitle files).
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
        path, name, problem = None, None, None
        try:
            path, name = _copy_picked(act, data.getData(), limit, too_large)
        except ValueError as e:
            problem = str(e)
        except Exception as e:
            print("VDL: could not read the picked file:", repr(e))
            problem = "VDL couldn't read that file - please try another one"
        Clock.schedule_once(lambda dt: on_picked(path, name, problem), 0)

    android_activity.bind(on_activity_result=result)
    intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType(mime)
    act.startActivityForResult(intent, PICK_REQUEST)


def _copy_picked(act, uri, limit=PICK_LIMIT, too_large=None):
    import tempfile
    resolver = act.getContentResolver()
    reported = None
    cursor = resolver.query(uri, ["_display_name"], None, None, None)
    if cursor is not None:
        try:
            if cursor.moveToFirst():
                reported = cursor.getString(0)
        finally:
            cursor.close()
    name = safe_picked_name(reported)
    if name is None:
        raise ValueError("That file has no usable name - rename it in your Files app and try again")
    folder = picked_dir(str(act.getFilesDir().getAbsolutePath()))
    os.makedirs(folder, exist_ok=True)
    prune_picked(folder)
    own = tempfile.mkdtemp(dir=folder)              # one folder per pick: names never clash
    dest = os.path.join(own, name)
    pfd = resolver.openFileDescriptor(uri, "r")
    try:
        with os.fdopen(pfd.detachFd(), "rb") as src, open(dest, "wb") as out:
            copied = 0
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > limit:
                    raise ValueError(too_large or "That file is too large to be a subtitle file")
                out.write(chunk)
    except BaseException:
        discard_picked(dest, str(act.getFilesDir().getAbsolutePath()))
        raise
    return dest, name
