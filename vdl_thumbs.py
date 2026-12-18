"""
vdl_thumbs.py - small pictures for the Library (v2.7).

Each finished download gets one JPEG in <app data>/library_thumbs/<id>.jpg,
made once in the background and remembered in the history (library_thumb):

  1. the preview picture VDL already saved when the link was collected,
  2. the source's thumbnail (one small download),
  3. a frame from the video itself / an audio file's cover picture
     (Android: MediaMetadataRetriever, desktop: ffmpeg when installed);
     a downloaded photo (3.1.1) is its own picture (JPEG/PNG up to 2 MB).

When nothing works "-" is stored so VDL does not try again every time.
"""

import os
import queue
import shutil
import subprocess
import sys
import threading

IS_ANDROID = hasattr(sys, "getandroidapilevel")
NONE = "-"                     # tried, no picture
WIDTH = 320
# (3.1.1) Photos: a JPEG/PNG up to this size is used as its own Library picture
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif", ".bmp"}
PHOTO_MAX_BYTES = 2 * 1024 * 1024


def thumb_path(folder, item_id):
    return os.path.join(folder, f"{item_id}.jpg")


def usable(value):
    """The stored library_thumb when it is a picture that still exists, else ''."""
    return value if value and value != NONE and os.path.isfile(value) else ""


def _copy(src, dest):
    if not src or not os.path.isfile(src) or os.path.getsize(src) < 100:
        return None
    tmp = dest + ".tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)
    return dest


def android_frame(video, dest):
    """A frame ~10% in (or the cover picture of an audio file). Android only."""
    from jnius import autoclass
    Retriever = autoclass("android.media.MediaMetadataRetriever")
    r = Retriever()
    out = None
    try:
        r.setDataSource(video)
        art = r.getEmbeddedPicture()
        if art:
            with open(dest + ".tmp", "wb") as fh:
                fh.write(bytes(bytearray(art)))
            os.replace(dest + ".tmp", dest)
            return dest
        dur = r.extractMetadata(Retriever.METADATA_KEY_DURATION)
        at_us = int(int(dur or 0) * 100)             # ms -> us, 10 %
        bmp = r.getFrameAtTime(at_us, Retriever.OPTION_CLOSEST_SYNC)
        if bmp is None:
            return None
        Bitmap = autoclass("android.graphics.Bitmap")
        w, h = bmp.getWidth(), bmp.getHeight()
        if w > WIDTH:
            bmp = Bitmap.createScaledBitmap(bmp, WIDTH, max(1, int(h * WIDTH / w)), True)
        stream = autoclass("java.io.FileOutputStream")(dest + ".tmp")
        try:
            bmp.compress(autoclass("android.graphics.Bitmap$CompressFormat").JPEG, 80, stream)
        finally:
            stream.close()
        os.replace(dest + ".tmp", dest)
        out = dest
    finally:
        try:
            r.release()
        except Exception:
            pass
    return out


def ffmpeg_frame(video, dest, ffmpeg=None):
    """Desktop: a frame 5 s in (or the cover picture) via ffmpeg, when it is installed."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    tmp = dest + ".tmp.jpg"
    for seek in (["-ss", "5"], []):                  # short clips: from the start
        try:
            subprocess.run([ffmpeg, "-y", "-v", "error", *seek, "-i", video, "-an", "-frames:v", "1",
                            "-vf", f"scale={WIDTH}:-2", tmp],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        if os.path.isfile(tmp) and os.path.getsize(tmp) > 100:
            os.replace(tmp, dest)
            return dest
    try:
        os.remove(tmp)
    except OSError:
        pass
    return None


def make(item, folder, download=None, frame=None, network_ok=True):
    """
    The picture for one history item (see the module notes). Returns the
    path, or None when there is none. download(url, path) / frame(video, path)
    are replaceable for tests. network_ok=False (Wi-Fi only on mobile data):
    nothing is downloaded - only local pictures are used.
    """
    os.makedirs(folder, exist_ok=True)
    dest = thumb_path(folder, item["id"])
    meta = item.get("meta") or {}
    try:
        if _copy(meta.get("thumb"), dest):
            return dest
    except OSError:
        pass
    if download is None:
        import vdl_sense
        download = vdl_sense.download_thumbnail
    if network_ok and item.get("thumbnail_url") and download(item["thumbnail_url"], dest):
        return dest
    video = item.get("file_path")
    ext = os.path.splitext(video or "")[1].lower()
    if ext in PHOTO_EXTS and video and os.path.isfile(video):    # (3.1.1) a photo is its own picture
        if ext in (".jpg", ".jpeg", ".png") and os.path.getsize(video) <= PHOTO_MAX_BYTES:
            try:
                if _copy(video, dest):
                    return dest
            except OSError:
                pass
        return None                                             # (not a video: no frame to take)
    if video and os.path.isfile(video):
        frame = frame or (android_frame if IS_ANDROID else ffmpeg_frame)
        try:
            if frame(video, dest):
                return dest
        except Exception as e:
            print("VDL: thumbnail:", e)
    return None


class Maker:
    """Makes missing Library pictures one at a time in the background."""

    def __init__(self, store, folder, on_change=None, download=None, frame=None, network_ok=None):
        self.store, self.folder = store, folder
        self.network_ok = network_ok or (lambda: True)     # False: Wi-Fi only and on mobile data
        self.on_change = on_change or (lambda: None)
        self._download, self._frame = download, frame
        self._queue = queue.Queue()
        self._queued = set()
        self._lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True).start()

    def want(self, items):
        """Queue the items whose picture is not made yet (cheap; call on every refresh)."""
        for item in items:
            if item.get("library_thumb") or not item.get("file_path"):
                continue
            with self._lock:
                if item["id"] in self._queued:
                    continue
                self._queued.add(item["id"])
            self._queue.put(item["id"])

    def wait_idle(self, timeout=30):
        import time
        end = time.time() + timeout
        while self._queue.unfinished_tasks and time.time() < end:
            time.sleep(0.05)

    def _work(self):
        while True:
            item_id = self._queue.get()
            try:
                item = self.store.get(item_id)
                if item and not item.get("library_thumb"):
                    online = bool(self.network_ok())
                    path = make(item, self.folder, self._download, self._frame, network_ok=online)
                    if path or online or not item.get("thumbnail_url"):
                        self.store.update(item_id, library_thumb=path or NONE)
                    else:                         # only the source's picture is left: try on Wi-Fi
                        with self._lock:
                            self._queued.discard(item_id)
                    if path:
                        self.on_change()
            except Exception as e:
                print("VDL: thumbnail:", e)
            finally:
                self._queue.task_done()
                if IS_ANDROID:
                    try:
                        import jnius
                        jnius.detach()
                    except Exception:
                        pass
