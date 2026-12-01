"""
main.py - VDL graphical app (Kivy). Runs on Android (built with buildozer)
and on desktop (Linux / Windows / macOS):  python3 main.py
"""

import os
import shutil
import subprocess
import sys
import threading
import time

os.environ.setdefault("KIVY_NO_ARGS", "1")
os.environ.setdefault("KIVY_LOG_MODE", "PYTHON")

from kivy.app import App  # noqa: E402
from kivy.clock import Clock, mainthread  # noqa: E402
from kivy.core.clipboard import Clipboard  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.lang import Builder  # noqa: E402
from kivy.metrics import dp  # noqa: E402
from kivy.properties import (BooleanProperty, ListProperty, NumericProperty,  # noqa: E402
                             StringProperty)
from kivy.storage.jsonstore import JsonStore  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402
from kivy.utils import get_color_from_hex as hexc  # noqa: E402

# On Android, yt-dlp ships as one zip (smaller install than ~1000 loose files).
_YTDLP_ZIP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "yt_dlp.zip")
if (hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ) and os.path.exists(_YTDLP_ZIP):
    sys.path.insert(0, _YTDLP_ZIP)

import vdl_core as core  # noqa: E402
import vdl_net  # noqa: E402
import vdl_store  # noqa: E402
import vdl_collect  # noqa: E402
import vdl_files  # noqa: E402
import vdl_ui as ui  # noqa: E402

WAITING = (core.RETRY_WAIT, core.WAITING_NETWORK)
SERVICE_WAIT_LIMIT = 30 * 60   # keep the background service this long for waiting downloads
HISTORY_ON_SCREEN = 100      # most recent downloads shown again when VDL opens
QUALITY_LABELS = {v[0]: k for k, v in core.QUALITIES.items()}
PARALLEL_LABELS = {f"{n} at a time": n for n in (1, 2, 3, 4, 5)}



# --------------------------------------------------------------------------- std streams
class _SafeStream:
    """
    Kivy replaces sys.stdout/sys.stderr with objects whose `.buffer` is a str.
    yt-dlp writes warnings to `stream.buffer`, which then crashes downloads with
    "'str' object has no attribute 'write'". This wrapper has no `.buffer`.
    """

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        try:
            return self._stream.write(text)
        except Exception:
            return 0

    def flush(self):
        try:
            self._stream.flush()
        except Exception:
            pass

    def isatty(self):
        return False


def fix_std_streams():
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:                                   # e.g. pythonw on Windows
            setattr(sys, name, _SafeStream(open(os.devnull, "w")))
        elif isinstance(getattr(stream, "buffer", None), str):
            setattr(sys, name, _SafeStream(stream))


# --------------------------------------------------------------------------- android helpers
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


# --------------------------------------------------------------------------- widgets
class AboutView(ModalView):
    version = StringProperty(core.__version__)
    author = StringProperty(core.AUTHOR)
    github = StringProperty(core.GITHUB_URL)
    linkedin = StringProperty(core.LINKEDIN_URL)
    repo = StringProperty(core.REPO_URL)

    def visit(self, url):
        open_url(url)


ACTIVE = (core.QUEUED, core.WORKING, core.MERGING)
FINISHED = (core.DONE, core.SKIPPED, core.MISSING)      # these live in the Library
# Activity order: what is moving first, then what waits, then what needs the user
ORDER = {core.WORKING: 0, core.MERGING: 0, core.QUEUED: 1, core.RETRY_WAIT: 2,
         core.WAITING_NETWORK: 2, core.PAUSED: 3, core.FAILED: 4, core.CANCELLED: 5}
TITLES = {"collect": "Collect", "activity": "Activity", "library": "Library", "settings": "Settings"}


class RestoredBatch:
    """Downloads loaded from history; looks like an ended DownloadManager to the UI."""
    _finished = True
    cancelled = False

    def __init__(self, jobs):
        self.all_jobs = jobs

    def cancel_job(self, job):
        pass

    def pause_job(self, job):
        pass

    def cancel(self):
        pass


class Root(BoxLayout):
    author = StringProperty(core.AUTHOR)
    version = StringProperty(core.__version__)
    tab = StringProperty("collect")
    title_text = StringProperty("Collect")
    update_text = StringProperty("")
    message = StringProperty("")
    collect_note = StringProperty("")
    activity_summary = StringProperty("")
    library_summary = StringProperty("")
    activity_badge = StringProperty("")
    activity_data = ListProperty([])
    library_data = ListProperty([])
    collect_data = ListProperty([])
    collect_summary = StringProperty("")
    share_starts = BooleanProperty(True)
    library_query = StringProperty("")
    library_category = StringProperty("All")
    library_empty = StringProperty("Finished downloads appear here.")
    chip_labels = ListProperty(["All", "Video", "Audio", "Torrents", "Files"])
    folder = StringProperty("")
    running = BooleanProperty(False)
    inset_top = NumericProperty(0)          # Android 15+: status bar / gesture bar areas
    inset_bottom = NumericProperty(0)
    can_clear = BooleanProperty(False)
    playlist = BooleanProperty(False)
    turbo = BooleanProperty(True)
    wifi_only = BooleanProperty(False)
    notify = BooleanProperty(True)
    can_open_folder = BooleanProperty(not core.IS_ANDROID)
    quality_values = ListProperty(list(QUALITY_LABELS))
    parallel_values = ListProperty(list(PARALLEL_LABELS))
    quality_label = StringProperty("Best available")
    parallel_label = StringProperty("3 at a time")

    def __init__(self, store, history=None, **kw):
        self.store = store
        self.history = history         # vdl_store.Store, or None when unavailable
        self._loading = True
        if store.exists("settings"):
            s = store.get("settings")
            self.quality_label = s.get("quality", self.quality_label)
            self.parallel_label = s.get("parallel", self.parallel_label)
            self.playlist = s.get("playlist", False)
            # v2.2.0 turns Turbo on by default (stored under a new key)
            self.turbo = s.get("turbo_v2", True)
            self.wifi_only = s.get("wifi_only", False)
            self.notify = s.get("notify", True)
            self.share_starts = s.get("share_starts", True)
        super().__init__(**kw)
        self.manager = None            # the batch new links are added to
        self.managers = []             # every batch whose downloads are still listed
        self.rows = {}                 # Activity row key -> (job, manager)
        self.library_items = {}        # Library row key -> history item / Job
        self._library_dirty = True
        self._library_search = Clock.create_trigger(self._search_now, 0.3)
        self._cancel_time = None
        self._message_until = 0
        self._previous_tab = "collect"
        self.service = ServiceKeeper(self)
        self.folder = self.default_folder()
        self.collect_note = self._collect_note()
        self._submit_lock = threading.RLock()
        self.scheduler = None
        self._restore_history()
        self.collector = None
        self._collect_dirty = True
        self.collect_items = {}
        if self.history is not None:
            # Collect: links waiting for a preview / decision, read in the background
            self.collector = vdl_collect.Collector(
                self.history, os.path.join(App.get_running_app().user_data_dir, "thumbs"),
                on_change=self._mark_collect_dirty).start()
        if self.history is not None:
            # starts downloads again after a temporary error / when the connection is back
            self.scheduler = core.Scheduler(self.history, self._submit,
                                            wifi_only=lambda: self.wifi_only).start()
            self.service.ensure_running()
        self._loading = False
        self._update = None
        Clock.schedule_interval(self._refresh, 0.5)
        threading.Thread(target=self._check_update, daemon=True).start()

    def _collect_note(self):
        if self.history is None:
            return "History is off in this window (another VDL window is open)."
        return ("Tap Preview to see what a link is - title, length, qualities and size - "
                "before downloading it.\n\nDownloads continue in the background, "
                "even after VDL is closed.")

    # ----- navigation
    def show_tab(self, name):
        if name == self.tab:
            return
        if self.tab != "settings":
            self._previous_tab = self.tab
        self.tab = name
        self.title_text = TITLES[name]
        self.ids.sm.current = name
        if name == "library":
            self._library_dirty = True
            self._refresh_library()

    def go_back(self):
        """Android back key / the back arrow. True when it was handled."""
        if self.tab == "settings":
            self.show_tab(self._previous_tab)
            return True
        if self.tab != "collect":
            self.show_tab("collect")
            return True
        return False

    @mainthread
    def _say_soon(self, text):
        """say() from a download thread (screen changes must happen on the main thread)."""
        self.say(text, 6)

    def say(self, text, seconds=4):
        self.message = text
        self._message_until = time.time() + seconds

    # ----- history
    def _restore_history(self):
        """Unfinished downloads from earlier sessions go back to Activity; the rest is the Library."""
        if self.history is None:
            return
        try:
            shown = (vdl_store.PAUSED, vdl_store.RETRY_WAIT, vdl_store.WAITING_NETWORK,
                     vdl_store.FAILED, vdl_store.CANCELLED)
            items = self.history.list_items(states=shown, limit=HISTORY_ON_SCREEN)
            resume = [self.history.get(i) for i in getattr(self.history, "recovered", ())]
        except Exception as e:
            print("VDL: could not read history:", e)
            return
        jobs = [core.Job.from_item(item, n) for n, item in enumerate(reversed(items), 1)]
        if jobs:
            self.managers.append(RestoredBatch(jobs))
        gave_up = len(getattr(self.history, "gave_up", ()))
        if gave_up:
            self.say(f"{gave_up} download{'s were' if gave_up != 1 else ' was'} interrupted "
                     "several times - see Activity", 8)
        resume = [item for item in resume if item]
        if resume:
            # downloads interrupted by closing VDL continue by themselves
            Clock.schedule_once(lambda dt: self._continue(resume), 0)

    def _continue(self, items):
        self._submit(items)
        n = len(items)
        self.say(f"Continuing {n} download{'s' if n != 1 else ''} from last time", 6)
        self.show_tab("activity")

    def _forget(self, job):
        """Remove a download from history (Remove / Clear)."""
        if self.history is None or job.item_id is None or job.status in ACTIVE:
            return
        try:
            self.history.delete(job.item_id)
        except Exception as e:
            print("VDL: could not update history:", e)

    # ----- settings / folders
    def default_folder(self):
        if core.IS_ANDROID:
            return android_output_dir()
        return os.path.expanduser(os.path.join("~", "Downloads", "Videos"))

    def set_choice(self, name, value):
        if getattr(self, name) != value:
            setattr(self, name, value)
            self.save_settings()

    def toggle(self, name):
        setattr(self, name, not getattr(self, name))
        if name == "wifi_only":                    # applies to downloads already running too
            for manager in self.managers:
                manager.wifi_only = self.wifi_only
        self.save_settings()

    def save_settings(self):
        if self._loading:
            return
        self.store.put("settings", quality=self.quality_label, parallel=self.parallel_label,
                       playlist=self.playlist, turbo_v2=self.turbo, wifi_only=self.wifi_only,
                       notify=self.notify, share_starts=self.share_starts)

    def open_folder(self):
        os.makedirs(self.folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(self.folder)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", self.folder])
        else:
            subprocess.Popen(["xdg-open", self.folder])

    # ----- updates / about
    def _check_update(self):             # background thread
        try:
            info = core.check_for_update(abi=android_abi() if core.IS_ANDROID else None)
            if info:
                self._show_update(info)
        finally:
            if core.IS_ANDROID:                # pyjnius: detach before the thread ends
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass

    @mainthread
    def _show_update(self, info):
        self._update = info
        self.update_text = f"Update available: v{info['version']}  -  tap to download"

    def open_update(self):
        if self._update:
            open_url(self._update.get("apk_url") or self._update["page_url"])

    def show_about(self):
        AboutView().open()

    # ----- adding links
    def paste(self):
        box = self.ids.link_input
        box.text = (box.text + "\n" + (Clipboard.paste() or "")).strip()
        box.focus = True

    def add_from_input(self):
        box = self.ids.link_input
        if self.add_links(box.text):
            box.text = ""
            box.focus = False

    def add_links(self, text):
        """Start the links in `text` right away (joining running downloads)."""
        urls = core.extract_urls(text if isinstance(text, str) else " ".join(text))
        if not urls:
            self.say("That doesn't look like a link (http://, https:// or magnet:)")
            return False
        new = [u for u in urls if not core.is_downloading(u)]
        if not new:
            self.say("Already downloading - see Activity")
            self.show_tab("activity")
            return True
        self._submit(new)
        n, skipped = len(new), len(urls) - len(new)
        self.say(f"Added {n} link{'s' if n != 1 else ''}" + (
            f" ({skipped} already downloading)" if skipped else ""))
        self.show_tab("activity")
        return True

    def _submit(self, entries):
        """
        Start links or history items (Resume / Retry), joining running downloads.
        Also called from the Scheduler's thread (automatic retries).
        """
        with self._submit_lock:
            if not (self.manager and self.manager.add(entries)):
                self._start_batch(entries)
        self.service.ensure_running()          # keep downloading when VDL is in the background

    def _start_batch(self, urls):
        self.folder = self.default_folder()
        quality = QUALITY_LABELS.get(self.quality_label, "best")
        jobs = PARALLEL_LABELS.get(self.parallel_label, 3)
        fix_std_streams()
        manager = core.DownloadManager(
            self.folder, quality=quality, jobs=jobs, playlist=self.playlist, turbo=self.turbo,
            state_dir=os.path.join(App.get_running_app().user_data_dir, "aria2"),
            on_log=lambda m: None, store=self.history, on_update=self._job_changed,
            auto_retry=self.history is not None, wifi_only=self.wifi_only)
        self.manager = manager
        self.managers.append(manager)
        self._cancel_time = None
        manager.start(urls)

    def _job_changed(self, job):
        """Called from download threads on every change: notify when one is finished."""
        if job.status == core.SKIPPED and not getattr(job, "_notified", False):
            job._notified = True
            self._say_soon(f"Already downloaded before: {job.title}. "
                           "To get it again: Preview, then Get")
        if job.status in (core.DONE, core.FAILED) and not getattr(job, "_notified", False):
            job._notified = True
            if job.status == core.DONE:
                self._library_dirty = True
            if self.notify:
                notify_finished(job)

    # ----- collect (preview before downloading)
    def _mark_collect_dirty(self):
        self._collect_dirty = True                 # (called from reader threads)

    def preview_from_input(self):
        box = self.ids.link_input
        if self.collect_links(box.text):
            box.text = ""
            box.focus = False

    def collect_links(self, text):
        """Add links to Collect for a preview instead of downloading them now."""
        urls = core.extract_urls(text if isinstance(text, str) else " ".join(text))
        if not urls:
            self.say("That doesn't look like a link (http://, https:// or magnet:)")
            return False
        if self.collector is None:
            self.say("Preview isn't available in this window - downloading instead")
            return self.add_links(text)
        added, existing = self.collector.add(urls, quality=QUALITY_LABELS.get(self.quality_label, "best"))
        self.say(f"Reading {added} link{'s' if added != 1 else ''}..." if added else "Already in Collect"
                 + (f" ({existing} already in Collect)" if added and existing else ""))
        self.show_tab("collect")
        return True

    def _refresh_collect(self):
        if not self._collect_dirty or self.collector is None:
            return
        self._collect_dirty = False
        try:
            items = self.collector.items()
        except Exception as e:
            print("VDL: could not read Collect:", e)
            return
        labels = {k: v[0] for k, v in core.QUALITIES.items()}
        data, self.collect_items, total, sized = [], {}, 0, 0
        for item in items:
            meta = item.get("meta") or {}
            key = f"col:{item['id']}"
            self.collect_items[key] = item
            parts = [p for p in (item.get("site"),
                                 core.human_time(item["duration_s"]) if item.get("duration_s") else None,
                                 item.get("uploader")) if p]
            sub, sub_color, chip, chip_style = "  -  ".join(parts), ui.MUTED, "", "ghost"
            a1, s1, a2 = "Get", "primary", "Remove"
            qualities = {q["key"]: q for q in meta.get("qualities") or []}
            chosen = qualities.get(item.get("quality") or "best")
            if not meta.get("probed"):
                sub = "Reading link..."
            elif meta.get("error"):
                sub, sub_color, chip = f"Couldn't read it: {meta['error']}", ui.RED, "Try again"
            elif meta.get("duplicate"):
                sub, chip, chip_style = "Already in your Library", "Open", "primary"
                a1, s1 = "Get again", "ghost"
            elif item.get("kind") == "torrent":
                sub = sub or "Torrent"
            elif chosen:
                size = f"  -  {core.human_size(chosen['size'])}" if chosen.get("size") else ""
                chip = f"{chosen['label']}{size}"
                if chosen.get("size"):
                    total, sized = total + chosen["size"], sized + 1
            else:
                chip = labels.get(item.get("quality") or "best", "Best available")
            if meta.get("playlist") and not meta.get("error"):
                sub = f"{meta['playlist']}  -  {sub}" if sub else meta["playlist"]
            data.append({"key": key, "title": item.get("title") or item["url"], "sub": sub,
                         "sub_color": hexc(sub_color), "thumb": meta.get("thumb") or "",
                         "chip": chip, "chip_style": chip_style,
                         "action": a1, "action_style": s1, "action2": a2, "action2_style": "ghost"})
        self.collect_data = data
        n = len(data)
        self.collect_summary = (f"{n} collected" + (f"  -  about {core.human_size(total)}" if sized else "")
                                if n else "")

    def collect_action(self, key, action):
        item = self.collect_items.get(key)
        if item is None or self.collector is None:
            return
        if action in ("Get", "Get again"):
            self._collect_start([item])
            self.say(f"Started: {item.get('title') or item['url']}")
        elif action == "Remove":
            self.collector.remove(item["id"])

    def collect_chip(self, key, row):
        """The chip under a collected link: choose quality / open the Library copy / read again."""
        item = self.collect_items.get(key)
        if item is None:
            return
        meta = item.get("meta") or {}
        if meta.get("error"):
            self.collector.retry(item["id"])
            return
        if meta.get("duplicate"):
            try:
                vdl_files.open_file(meta["duplicate"]["file_path"])
            except vdl_files.FileProblem as e:
                self.say(str(e))
            return
        choices = meta.get("qualities") or [{"key": k, "label": v[0], "size": None}
                                            for k, v in core.QUALITIES.items()]
        from kivy.uix.dropdown import DropDown
        dropdown = DropDown(auto_width=False, width=dp(200))
        for q in choices:
            text = q["label"] + (f"  -  {core.human_size(q['size'])}" if q.get("size") else "")
            button = ui.FlatButton(text=text, size_hint_y=None, height=dp(44), font_size="13sp")
            button.style = "primary" if q["key"] == (item.get("quality") or "best") else "ghost"
            button.bind(on_release=lambda b, k=q["key"]: (self.collector.set_quality(item["id"], k),
                                                          dropdown.dismiss()))
            dropdown.add_widget(button)
        anchor = [c for c in row.walk(restrict=True) if isinstance(c, ui.FlatButton) and c.text == row.chip]
        dropdown.open(anchor[0] if anchor else row)

    def collect_get_all(self):
        if self.collector is None:
            return
        items = self.collector.ready()
        start = [i for i in items if not (i.get("meta") or {}).get("duplicate")
                 and not (i.get("meta") or {}).get("error")]
        held = len(items) - len(start)
        if not start:
            self.say("Nothing to start - these are already in your Library or couldn't be read")
            return
        self._collect_start(start)
        self.say(f"Started {len(start)} download{'s' if len(start) != 1 else ''}"
                 + (f" - {held} left in Collect (already downloaded or unreadable)" if held else ""))
        self.show_tab("activity")

    def collect_clear(self):
        if self.collector is not None:
            self.collector.remove(*[i["id"] for i in self.collector.items()])

    def _collect_start(self, items):
        self._submit(items)
        self._mark_collect_dirty()

    # ----- row buttons
    def row_action(self, key, action):
        if key.startswith("lib:"):
            return self.library_action(key, action)
        if key.startswith("col:"):
            return self.collect_action(key, action)
        job, manager = self.rows.get(key, (None, None))
        if job is None:
            return
        if action == "Pause" and job.status in ACTIVE:
            manager.pause_job(job)
        elif action == "Cancel" and job.status in ACTIVE:
            manager.cancel_job(job)
        elif action == "Cancel" and job.status in (core.PAUSED,) + WAITING:
            self._set_history_state(job, vdl_store.CANCELLED)
            job.status = core.CANCELLED
        elif action in ("Resume", "Retry", "Try now") and job.status in (
                core.PAUSED, core.FAILED, core.CANCELLED) + WAITING:
            self.resume(job)
        elif action == "Remove":
            self._forget(job)
            job.hidden = True
        self._refresh(0)

    def resume(self, job):
        """Resume / Retry: the same history item continues (its old row is replaced)."""
        item = None
        if self.history is not None and job.item_id is not None:
            try:
                item = self.history.get(job.item_id)
            except Exception as e:
                print("VDL: could not read history:", e)
        if core.is_downloading(job.url):
            self.say("Already downloading")
            return
        self._submit([item] if item else [job.url])
        self.say("Resuming..." if job.status == core.PAUSED else "Trying again...")

    def _set_history_state(self, job, state):
        if self.history is None or job.item_id is None:
            return
        try:
            self.history.transition(job.item_id, state, detail="by user")
        except Exception as e:
            print("VDL: could not update history:", e)

    def row_details(self, key):
        if key.startswith("col:"):
            item = self.collect_items.get(key)
            if item is not None:
                job = core.Job.from_item(dict(item, state=vdl_store.QUEUED))
                job.status, job.note = core.QUEUED, ""
                job.error = (item.get("meta") or {}).get("error")
                self.show_job_details(job)
            return
        if key.startswith("lib:"):
            entry = self.library_items.get(key)
            job = core.Job.from_item(entry) if isinstance(entry, dict) else entry
            if job is not None:
                actions = []
                if job.filepath and job.status == core.DONE:
                    actions += ["Open", "Share" if core.IS_ANDROID else "Folder"]
                actions.append("Remove")
                self.show_job_details(job, actions=[(a, lambda a=a: self.library_action(key, a))
                                                    for a in actions])
        else:
            job = self.rows.get(key, (None, None))[0]
            if job is not None:
                self.show_job_details(job)

    def show_job_details(self, job, actions=()):
        """Full details of one download - including the complete error message.
        `actions`: (label, callback) buttons shown under the details."""
        from kivy.uix.label import Label
        from kivy.uix.popup import Popup
        from kivy.uix.scrollview import ScrollView
        from kivy.utils import escape_markup as esc      # titles/errors may contain [ ] &
        lines = [f"[b]{esc(job.title)}[/b]", "", f"Status: {esc(job.status_text())}", f"Link: {esc(job.url)}"]
        if job.error:
            lines += ["", "[b]Error[/b]", esc(job.error)]
        if job.filepath:
            lines += ["", f"Saved to: {esc(job.filepath)}"]
        if job.resumable is not None and job.status not in FINISHED:
            lines += ["", "If paused or interrupted: " + (
                "continues where it stopped" if job.resumable else "starts again from the beginning")]
        label = Label(text="\n".join(lines), markup=True, font_size="13sp", halign="left",
                      valign="top", size_hint_y=None, color=hexc(ui.WHITE))
        label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                   texture_size=lambda w, v: setattr(w, "height", v[1]))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(label)
        content = BoxLayout(orientation="vertical", spacing=dp(10))
        content.add_widget(scroll)
        popup = Popup(title="Download details", content=content, size_hint=(0.92, 0.6),
                      title_color=hexc(ui.WHITE), separator_color=hexc(ui.SILVER),
                      background="", background_color=hexc(ui.SURFACE))
        if actions:
            row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
            for n, (text, callback) in enumerate(actions):
                button = ui.FlatButton(text=text, font_size="13sp")
                button.style = "primary" if n == 0 and text != "Remove" else "ghost"
                button.bind(on_release=lambda b, cb=callback: (popup.dismiss(), cb()))
                row.add_widget(button)
            content.add_widget(row)
        popup.open()

    def clear_finished(self):
        """Activity: remove failed / cancelled downloads from the list (and history)."""
        for job, _ in list(self.rows.values()):
            if job.status in (core.FAILED, core.CANCELLED):
                self._forget(job)
                job.hidden = True
        self._refresh(0)

    def pause_all(self):
        for manager in self.managers:
            for job in list(manager.all_jobs):
                if job.status in ACTIVE and not job.stop_requested:
                    manager.pause_job(job)
        self.say("Pausing all downloads - tap Resume to continue")

    def cancel_all(self):
        for manager in self.managers:
            manager.cancel()
        self._cancel_time = time.time()

    # ----- library
    def set_library_query(self, text):
        self.library_query = text
        self._library_search()                 # search shortly after typing stops

    def _search_now(self, *_):
        self._library_dirty = True
        self._refresh_library()

    def set_library_category(self, category):
        self.library_category = category
        self._search_now()

    def library_action(self, key, action):
        entry = self.library_items.get(key)
        if entry is None:
            return
        path = entry.get("file_path") if isinstance(entry, dict) else entry.filepath
        try:
            if action == "Open":
                vdl_files.open_file(path)
            elif action == "Share":
                vdl_files.share_file(path)
            elif action == "Folder":
                vdl_files.show_in_folder(path)
            elif action == "Remove":
                self._remove_from_library(entry)
        except vdl_files.FileProblem as e:
            self.say(str(e))
            if "deleted or moved" in str(e):
                self._mark_missing(entry)
        except Exception as e:
            print("VDL: could not open the file:", e)
            self.say("Could not open the file")

    def _remove_from_library(self, entry):
        """Removes the entry from VDL's list only - the file itself is kept."""
        if isinstance(entry, dict):
            try:
                self.history.delete(entry["id"])
            except Exception as e:
                print("VDL: could not update history:", e)
        else:
            entry.hidden = True
        self.say("Removed from the Library (the file is kept)")
        self._search_now()

    def _mark_missing(self, entry):
        if isinstance(entry, dict) and entry.get("state") == vdl_store.DONE:
            try:
                self.history.transition(entry["id"], vdl_store.MISSING, detail="file not found")
            except Exception:
                pass
            self._search_now()

    def _library_entries(self):
        query, category = self.library_query.strip(), self.library_category
        category = None if category == "All" else category
        if self.history is not None:
            try:
                return self.history.library(query, category), self.history.library_counts()
            except Exception as e:
                print("VDL: could not read history:", e)
                return [], {}
        # no history: this session's finished downloads
        jobs = [j for m in reversed(self.managers) for j in reversed(list(m.all_jobs))
                if j.status in FINISHED and not getattr(j, "hidden", False)]
        counts = {c: 0 for c in vdl_store.Store.CATEGORIES}
        for j in jobs:
            j._category = core.classify_file(j.filepath or "", j.torrent)[1]
            counts[j._category] += 1
        counts["All"] = len(jobs)
        words = query.lower().split()
        jobs = [j for j in jobs if (not category or j._category == category)
                and all(w in f"{j.title} {j.site or ''} {j.filepath or ''}".lower() for w in words)]
        return jobs, counts

    def _refresh_library(self):
        if not self._library_dirty:
            return
        self._library_dirty = False
        entries, counts = self._library_entries()
        self.chip_labels = [f"{c}  {counts.get(c, 0)}" if counts.get(c) else c
                            for c in ("All",) + vdl_store.Store.CATEGORIES]
        data, self.library_items, total = [], {}, 0
        for entry in entries:
            if isinstance(entry, dict):
                key, title = f"lib:{entry['id']}", entry.get("title") or entry["url"]
                size, missing = entry.get("bytes_total") or 0, entry["state"] == vdl_store.MISSING
                when, site = entry.get("finished_at"), entry.get("site")
                skipped = entry["state"] == vdl_store.SKIPPED
                has_file = bool(entry.get("file_path"))
            else:
                key, title = f"lib:j{id(entry)}", entry.title
                size, missing, when, site = entry.total or 0, False, entry.finished, entry.site
                skipped = entry.status == core.SKIPPED
                has_file = bool(entry.filepath)
            self.library_items[key] = entry
            total += size if not missing else 0
            parts = [site] if site else []
            if missing:
                parts.append("file was deleted or moved")
            elif skipped:
                parts.append("already downloaded before")
            elif size:
                parts.append(core.human_size(size))
            if when:
                parts.append(time.strftime("%d %b %Y, %H:%M", time.localtime(when)))
            if missing or not has_file:
                actions = ("Remove", "ghost", "", "ghost")
            else:
                actions = ("Open", "primary", "Share" if core.IS_ANDROID else "Folder", "ghost")
            data.append({"key": key, "title": title, "sub": "  -  ".join(parts), "missing": missing,
                         "action": actions[0], "action_style": actions[1],
                         "action2": actions[2], "action2_style": actions[3]})
        self.library_data = data
        n = len(data)
        filtered = bool(self.library_query.strip()) or self.library_category != "All"
        self.library_summary = (f"{n} {'found' if filtered else 'download' + ('s' if n != 1 else '')}"
                                + (f"  -  {core.human_size(total)}" if total else "") if n else "")
        self.library_empty = ("Nothing matches - try other words or All."
                              if filtered else "Finished downloads appear here.")

    # ----- screen refresh
    def _batch_over(self, manager):
        # A job stuck on a network request may not notice Cancel at once:
        # treat cancelled batches as over after a few seconds (they won't start).
        return manager._finished or (manager.cancelled and self._cancel_time
                                     and time.time() - self._cancel_time > 8)

    def force_redraw(self):
        """
        Repaint everything. After VDL was in the background Android hands back
        a new drawing surface, but Kivy only draws when something changes, so
        the screen stayed black/frozen until the user touched a button.
        A tiny opacity change (invisible) makes Kivy redraw the whole screen.
        """
        self.opacity = 0.99
        Clock.schedule_once(lambda dt: setattr(self, "opacity", 1), 0.05)

    def _listed_jobs(self):
        """(job, manager) pairs for Activity: newest copy of each history item only."""
        seen_items, out = set(), []
        for manager in reversed(self.managers):
            for job in reversed(list(manager.all_jobs)):
                if getattr(job, "hidden", False):
                    continue
                if job.item_id is not None:
                    if job.item_id in seen_items:
                        continue                 # resumed/retried: the newer job replaces it
                    seen_items.add(job.item_id)
                out.append((job, manager))
        out.reverse()
        return out

    def _refresh(self, dt):
        # The clock stops while VDL is in the background: a long gap between
        # ticks means we just came back, so repaint the screen.
        now = time.time()
        if now - getattr(self, "_last_tick", now) > 1.5:
            self.force_redraw()
        self._last_tick = now
        if self.message and now > self._message_until:
            self.message = ""

        listed = self._listed_jobs()
        active_rows = [(j, m) for j, m in listed if j.status not in FINISHED]
        active_rows.sort(key=lambda jm: ORDER.get(jm[0].status, 9))
        self.rows = {f"j{id(j)}": (j, m) for j, m in active_rows}
        data = [self._row_data(j, m) for j, m in active_rows]
        if data != self.activity_data:
            self.activity_data = data

        # Forget batches that are over and have nothing left in Activity
        listed_ids = {id(j) for j, _ in active_rows}
        self.managers = [m for m in self.managers if not self._batch_over(m)
                         or any(id(j) in listed_ids for j in m.all_jobs)]
        if self.manager is not None and self._batch_over(self.manager):
            self.manager = None

        jobs = [j for j, _ in active_rows]
        running = any(not self._batch_over(m) and not isinstance(m, RestoredBatch) for m in self.managers)
        moving = sum(j.status in (core.WORKING, core.MERGING) for j in jobs)
        queued = sum(j.status == core.QUEUED for j in jobs)
        waiting = sum(j.status in WAITING for j in jobs)
        paused = sum(j.status == core.PAUSED for j in jobs)
        failed = sum(j.status == core.FAILED for j in jobs)
        speed = sum((j.speed or 0) for j in jobs if j.status == core.WORKING)
        self.running = running and (moving + queued) > 0
        self.can_clear = any(j.status in (core.FAILED, core.CANCELLED) for j in jobs)
        parts = []
        if moving:
            parts.append(f"{moving} downloading" + (f"  -  [b]{core.human_size(speed)}/s[/b]" if speed else ""))
        if queued:
            parts.append(f"{queued} queued")
        if waiting:
            parts.append(f"{waiting} waiting")
        if paused:
            parts.append(f"{paused} paused")
        if failed:
            parts.append(f"[color={ui.RED}]{failed} failed[/color]")
        self.activity_summary = "  -  ".join(parts)
        busy = moving + queued + waiting
        self.activity_badge = str(busy) if busy else ""
        if self._library_dirty and self.tab == "library":
            self._refresh_library()
        self._refresh_collect()

    def _row_data(self, job, manager):
        status = job.status_text()
        bar, status_color = ui.PROGRESS["active"], ui.MUTED
        progress = job.percent / 100.0 if job.status == core.WORKING else 0
        over = self._batch_over(manager)
        a1 = a2 = ""
        s1 = s2 = "ghost"
        if job.status in ACTIVE and (job.stop_requested or manager.cancelled):
            pausing = job.pause_requested and not manager.cancelled
            status = ("Paused" if pausing else "Cancelled") if over else (
                "Pausing..." if pausing else "Cancelling...")
        elif job.status == core.MERGING:              # almost done: pausing would only lose time
            a1, s1, progress = "Cancel", "danger", 1
            status_color = ui.SILVER
        elif job.status in ACTIVE:
            a1, a2, s2 = "Pause", "Cancel", "danger"
            status_color = ui.SILVER if job.status == core.WORKING else ui.MUTED
        elif job.status == core.PAUSED:
            a1, s1, a2 = "Resume", "primary", "Cancel"
            bar = ui.PROGRESS["idle"]
            progress = job.downloaded / job.total if job.total else 0
        elif job.status in WAITING:
            a1, s1, a2 = "Try now", "primary", "Cancel"
            bar = ui.PROGRESS["idle"]
            progress = job.downloaded / job.total if job.total else 0
        elif job.status == core.FAILED:
            a1, s1, a2 = "Retry", "primary", "Remove"
            bar, status_color = ui.PROGRESS["error"], ui.RED
        else:                                          # cancelled
            a1, s1, a2 = "Retry", "primary", "Remove"
        return {"key": f"j{id(job)}", "title": job.title, "status": status,
                "progress": progress, "bar": hexc(bar), "status_color": hexc(status_color),
                "action": a1, "action_style": s1, "action2": a2, "action2_style": s2}


def open_history(folder):
    """The history database, after start-up recovery; None if it can't be used."""
    try:
        history = vdl_store.Store.open_in(folder)
    except vdl_store.StoreLocked:
        print("VDL: another VDL window is open - this one keeps no history")
        return None
    except Exception as e:                      # never stop VDL from starting
        print("VDL: history unavailable:", e)
        return None
    try:
        if history.reset_reason:
            print("VDL:", history.reset_reason)
        history.recover()
        history.check_files()
    except Exception as e:
        print("VDL: history check failed:", e)
    return history


class VDLApp(App):
    title = "VDL - Fast Video Downloader"
    icon = "assets/icon.png"

    def build(self):
        fix_std_streams()
        Window.clearcolor = hexc(ui.BG)
        Window.softinput_mode = "below_target"
        Builder.load_string(ui.KV)
        Window.bind(on_keyboard=self._on_key)
        store = JsonStore(os.path.join(self.user_data_dir, "settings.json"))
        self.history = open_history(self.user_data_dir)
        self.root_widget = Root(store, history=self.history)
        if core.IS_ANDROID:
            self._setup_android()
        return self.root_widget

    def _setup_android(self):
        from android import activity
        from jnius import autoclass
        sdk_int = autoclass("android.os.Build$VERSION").SDK_INT
        if sdk_int < 30:   # Android 10 and older need storage permission for Download/
            from android.permissions import Permission, request_permissions
            request_permissions([Permission.WRITE_EXTERNAL_STORAGE, Permission.READ_EXTERNAL_STORAGE],
                                lambda *a: self._refresh_folder())
        # The link VDL was opened with (or shared while it was starting - see
        # tools/patch_p4a.sh fix 4) is read BEFORE listening for new ones, so
        # one link is never handled twice.
        start_intent = autoclass("org.kivy.android.PythonActivity").mActivity.getIntent()
        activity.bind(on_new_intent=self._on_new_intent)
        android_preload_classes()             # before any background thread needs them
        self._apply_insets()
        # Start the download engine for torrents / 16-connection files now, while idle
        core.prestart_aria2(self.root_widget.default_folder(),
                            os.path.join(self.user_data_dir, "aria2"))
        android_ask_notification_permission()
        FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY = 0x00100000
        if start_intent is not None and not (start_intent.getFlags() & FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY):
            Clock.schedule_once(lambda dt: self._on_new_intent(start_intent), 0.5)

    def _apply_insets(self, tries=10):
        """Keep the layout out of the system bars (Android 15+ edge to edge)."""
        try:
            insets = android_system_bar_insets()
        except Exception as e:
            print("VDL: could not read the system bar sizes:", e)
            return
        if insets is None:
            if tries:
                Clock.schedule_once(lambda dt: self._apply_insets(tries - 1), 0.3)
            return
        self.root_widget.inset_top, self.root_widget.inset_bottom = insets

    def _on_key(self, window, key, *args):
        """Android back key: close Settings / go to Collect before leaving the app."""
        if key == 27 and getattr(self, "root_widget", None) is not None:
            return self.root_widget.go_back()
        return False

    def on_stop(self):
        scheduler = getattr(getattr(self, "root_widget", None), "scheduler", None)
        if scheduler:
            scheduler.stop()
        if getattr(self, "history", None) is not None:
            self.history.close()        # unfinished items are recovered on the next start

    def on_pause(self):
        # Keep running in the background (downloads continue; see VdlDownloadService)
        return True

    def on_resume(self):
        # Android may hand back a new drawing surface after the app was in the
        # background; repaint, or the screen can stay black/stale until something
        # changes.
        def redraw(dt):
            try:
                if core.IS_ANDROID:
                    self._apply_insets(0)
                Window.update_viewport()
                if self.root_widget:
                    self.root_widget.force_redraw()
            except Exception:
                pass
        for delay in (0.1, 1.0):
            Clock.schedule_once(redraw, delay)

    @mainthread
    def _refresh_folder(self):
        self.root_widget.folder = self.root_widget.default_folder()

    @mainthread
    def _on_new_intent(self, intent):
        # Shared links, tapped magnet links and opened .torrent files all become
        # new downloads right away (joining any that are already running).
        text, start_now = android_intent_links(intent)
        if text:
            root = self.root_widget
            if start_now or root.share_starts:     # tapped magnet / .torrent always start
                root.add_links(text)
            else:
                root.collect_links(text)


if __name__ == "__main__":
    if not core.IS_ANDROID:
        Window.size = (dp(420), dp(820))
    VDLApp().run()
