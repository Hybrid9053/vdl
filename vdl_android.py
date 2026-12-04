"""
vdl_android.py - VDL's Android glue: shared-storage folders, the app's Java
classes, system-bar insets, notifications, the background download service,
links handed over by Android, and opening web links.

Moved unchanged from main.py in v2.9.0 (WP3); main.py imports every name from
here, so its call sites are the same. No Kivy here.

android_preload_classes() must run on the MAIN thread first, at app start
(main.py, VDLApp.on_start): app Java classes looked up from a background thread
get ClassNotFoundException (the v2.5 lesson). Everything that uses _JAVA
relies on that.
"""

import os
import shutil
import subprocess
import threading
import time

import vdl_core as core
import vdl_net

SERVICE_WAIT_LIMIT = 30 * 60   # keep the background service this long for waiting downloads


def android_public_dir():
    """Download/VDL in shared storage (whether or not VDL may write there)."""
    from android.storage import primary_external_storage_path
    return os.path.join(primary_external_storage_path(), "Download", "VDL")


def android_output_dir():
    """Public Download/VDL folder, or the app's own folder if that is not writable."""
    from jnius import autoclass
    try:
        from android.storage import primary_external_storage_path
        folder = os.path.join(primary_external_storage_path(), "Download", "VDL")
        os.makedirs(folder, exist_ok=True)
        test = os.path.join(folder, ".vdl_write_test")
        with open(test, "w") as fh:
            fh.write("ok")
        os.remove(test)
        return folder
    except Exception:
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        return activity.getExternalFilesDir(None).getAbsolutePath()


def android_abi():
    """This phone's main CPU type, e.g. 'arm64-v8a' (used to pick the right update APK)."""
    try:
        from jnius import autoclass
        return autoclass("android.os.Build").SUPPORTED_ABIS[0]
    except Exception:
        return None


# Java classes of the app itself must be looked up on the main thread: a
# background thread uses the system class loader and gets ClassNotFoundException.
_JAVA = {}


def android_preload_classes():
    """Call once on the main thread (app start)."""
    from jnius import autoclass
    _JAVA["activity"] = autoclass("org.kivy.android.PythonActivity").mActivity
    _JAVA["service"] = autoclass("org.vdlapp.vdl.VdlDownloadService")
    _JAVA["updater"] = autoclass("org.vdlapp.vdl.VdlUpdater")
    vdl_net.set_android_context(_JAVA["activity"])


def android_system_bar_insets():
    """
    (top, bottom) pixels covered by the status bar and the navigation / gesture
    bar. Android 15+ draws apps that target it edge to edge, so VDL must keep
    its header and tab bar out of those areas itself. (0, 0) on older Android,
    where the window already excludes the bars.
    """
    from jnius import autoclass
    if autoclass("android.os.Build$VERSION").SDK_INT < 35:
        return 0, 0
    view = _JAVA["activity"].getWindow().getDecorView()
    insets = view.getRootWindowInsets()
    if insets is None:
        return None                                   # not attached yet: try again later
    kinds = autoclass("android.view.WindowInsets$Type")
    bars = insets.getInsets(kinds.systemBars() | kinds.displayCutout())
    return bars.top, bars.bottom


def notify_finished(job):
    """'Ready: <title>' / 'Failed: <title>' notification (Android; desktop: notify-send if present)."""
    done = job.status == core.DONE
    title = ("Ready: " if done else "Download failed: ") + (job.title or job.url)[:120]
    text = ("Saved to " + os.path.basename(job.filepath or "") if done and job.filepath
            else (job.error or "Tap to see the details in VDL"))
    try:
        if core.IS_ANDROID:
            nid = (job.item_id or abs(hash(job.url))) % 100000
            _JAVA["service"].notifyFinished(_JAVA["activity"], nid, title, text)
        elif shutil.which("notify-send"):
            subprocess.Popen(["notify-send", "-a", "VDL", title, text],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("VDL: notification failed:", e)


def android_background_service(text=None):
    """
    Keep downloading when VDL is in the background: start (or update) the
    foreground service with a progress notification; text=None stops it.
    Safe to call from any thread once android_preload_classes() has run.
    """
    try:
        activity, service = _JAVA["activity"], _JAVA["service"]
        if text is None:
            service.stop(activity)
        else:
            service.update(activity, text)
    except Exception as e:
        print("VDL: background service unavailable:", e)


class ServiceKeeper:
    """
    Keeps Android's foreground service (notification + wake lock) in step with
    the downloads from its own thread. The Kivy clock pauses while VDL is in
    the background, so it cannot be used for this: the notification would
    freeze and the service would stay on after downloads finish.
    """

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.thread = None

    def ensure_running(self):
        """Call after starting or adding downloads."""
        if not core.IS_ANDROID:
            return
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True)
                self.thread.start()

    def _active(self):
        return [m for m in list(self.root.managers) if not m._finished]

    def _waiting(self):
        scheduler = getattr(self.root, "scheduler", None)
        return scheduler.count_waiting() if scheduler else 0

    def _loop(self):
        last = None
        busy_at = time.time()
        for _ in range(120):                    # the app's Java classes load on the main thread
            if "service" in _JAVA:            # (loaded last)
                break
            time.sleep(0.5)
        try:
            android_keep_screen_on(True)
            while True:
                with self.lock:
                    managers = self._active()
                    waiting = self._waiting()
                    if managers:
                        busy_at = time.time()
                    elif waiting and time.time() - busy_at < SERVICE_WAIT_LIMIT:
                        # downloads waiting to retry / for the connection: stay a while
                        text = f"{waiting} waiting - VDL continues them automatically"
                        if text != last:
                            android_background_service(text)
                            last = text
                        managers = None
                    else:                              # everything finished: stop now
                        self.thread = None
                        android_background_service(None)
                        android_keep_screen_on(False)
                        return
                if managers is None:
                    time.sleep(2)
                    continue
                jobs = [j for m in managers for j in list(m.all_jobs)]
                active = sum(j.status in (core.WORKING, core.MERGING) for j in jobs)
                done = sum(j.status == core.DONE for j in jobs)
                speed = sum((j.speed or 0) for j in jobs if j.status == core.WORKING)
                text = (f"{active} downloading  -  {core.human_size(speed)}/s  -  {done}/{len(jobs)} done"
                        if active else f"Preparing downloads...  -  {done}/{len(jobs)} done")
                if text != last:
                    android_background_service(text)
                    last = text
                time.sleep(2)
        except Exception as e:
            print("VDL: service keeper stopped:", e)
            with self.lock:
                self.thread = None
        finally:
            try:                                       # pyjnius: detach before the thread ends
                from jnius import detach
                detach()
            except Exception:
                pass


def android_ask_notification_permission():
    """Android 13+ needs permission to SHOW the download notification."""
    try:
        from jnius import autoclass
        if autoclass("android.os.Build$VERSION").SDK_INT >= 33:
            from android.permissions import request_permissions
            request_permissions(["android.permission.POST_NOTIFICATIONS"])
    except Exception:
        pass


def android_keep_screen_on(on):
    try:
        from android.runnable import run_on_ui_thread
        from jnius import autoclass

        @run_on_ui_thread
        def apply():
            window = autoclass("org.kivy.android.PythonActivity").mActivity.getWindow()
            flag = autoclass("android.view.WindowManager$LayoutParams").FLAG_KEEP_SCREEN_ON
            if on:
                window.addFlags(flag)
            else:
                window.clearFlags(flag)
        apply()
    except Exception:
        pass


def android_intent_links(intent):
    """
    Links handed to VDL by Android. Returns (text, start_now):
      * Share menu (SEND): the shared text; the user starts it themselves.
      * A tapped magnet link (VIEW magnet:...): start right away, like a torrent app.
      * An opened .torrent file (VIEW content://...): copied into the app's
        private storage and started right away.
    """
    try:
        if intent is None:
            return "", False
        action = intent.getAction()
        if action == "android.intent.action.SEND":
            return intent.getStringExtra("android.intent.extra.TEXT") or "", False
        if action == "android.intent.action.VIEW":
            data = intent.getDataString() or ""
            if data.lower().startswith(("magnet:", "http://", "https://")):
                return data, True
            uri = intent.getData()
            if uri is not None and uri.getScheme() in ("content", "file"):
                path = android_copy_torrent(uri)
                if path:
                    from urllib.parse import quote
                    return "file://" + quote(path), True
    except Exception as e:
        print("VDL: could not read the link from Android:", e)
    return "", False


def android_copy_torrent(uri):
    """Copy a .torrent file Android gave us (content:// URI) into private storage."""
    from jnius import autoclass
    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    resolver = activity.getContentResolver()
    name = "download.torrent"
    cursor = resolver.query(uri, None, None, None, None)
    if cursor is not None:
        try:
            column = cursor.getColumnIndex("_display_name")
            if column >= 0 and cursor.moveToFirst():
                name = cursor.getString(column) or name
        finally:
            cursor.close()
    pfd = resolver.openFileDescriptor(uri, "r")
    with os.fdopen(pfd.detachFd(), "rb") as fh:
        data = fh.read(50 * 1024 * 1024 + 1)
    if len(data) > 50 * 1024 * 1024:           # never pass on a silently cut-off file
        print("VDL: .torrent file larger than 50 MB, ignored")
        return None
    if not data.startswith(b"d"):              # torrent files are bencoded dictionaries
        return None
    safe = "".join(c for c in os.path.basename(name) if c not in '\\/:*?"<>|') or "download"
    if not safe.lower().endswith(".torrent"):
        safe += ".torrent"
    folder = os.path.join(activity.getFilesDir().getAbsolutePath(), "torrents")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, safe)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def open_url(url):
    """Open a link in the browser (Android intent or desktop web browser)."""
    if core.IS_ANDROID:
        try:
            from jnius import autoclass
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            autoclass("org.kivy.android.PythonActivity").mActivity.startActivity(intent)
        except Exception:
            pass
    else:
        import webbrowser
        webbrowser.open(url)
