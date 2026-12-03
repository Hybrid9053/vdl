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
import vdl_subtitles as subs  # noqa: E402
import vdl_collect  # noqa: E402
import vdl_files  # noqa: E402
import vdl_player  # noqa: E402
import vdl_thumbs  # noqa: E402
import vdl_legacy  # noqa: E402
import vdl_update  # noqa: E402
import vdl_ui as ui  # noqa: E402

WAITING = (core.RETRY_WAIT, core.WAITING_NETWORK)
SERVICE_WAIT_LIMIT = 30 * 60   # keep the background service this long for waiting downloads
HISTORY_ON_SCREEN = 100      # most recent downloads shown again when VDL opens
QUALITY_LABELS = {v[0]: k for k, v in core.QUALITIES.items()}
PLAYER_LABELS = {"vdl": "In VDL", "ask": "Ask every time", "external": "In another app"}
PLAYER_KEYS = {v: k for k, v in PLAYER_LABELS.items()}
SUB_MODE_LABELS = {"ask": "Ask me", "auto": "Automatic", "never": "Never"}
SUB_MODE_KEYS = {v: k for k, v in SUB_MODE_LABELS.items()}
SUB_LANG_CHOICES = {"English, then Swahili": ["en", "sw"], "Swahili, then English": ["sw", "en"],
                    "English only": ["en"], "Swahili only": ["sw"]}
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


# --------------------------------------------------------------------------- widgets
class AboutView(ModalView):
    version = StringProperty(core.__version__)
    author = StringProperty(core.AUTHOR)
    github = StringProperty(core.GITHUB_URL)
    linkedin = StringProperty(core.LINKEDIN_URL)
    repo = StringProperty(core.REPO_URL)

    def visit(self, url):
        open_url(url)

    def show_licences(self):
        """The open-source licences of everything VDL uses (vdl_notices)."""
        from kivy.uix.label import Label
        from kivy.uix.popup import Popup
        from kivy.uix.scrollview import ScrollView
        import vdl_notices
        label = Label(text=vdl_notices.text(), font_size="11sp", halign="left", valign="top",
                      size_hint_y=None, color=hexc(ui.WHITE))
        label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                   texture_size=lambda w, v: setattr(w, "height", v[1]))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(label)
        box = BoxLayout(orientation="vertical", spacing=dp(8))
        box.add_widget(scroll)
        close = ui.FlatButton(text="Close", size_hint_y=None, height=dp(46))
        box.add_widget(close)
        popup = Popup(title="Open-source licences", content=box, size_hint=(0.94, 0.9),
                      title_color=hexc(ui.WHITE), separator_color=hexc(ui.SILVER),
                      background="", background_color=hexc(ui.SURFACE))
        close.bind(on_release=lambda b: popup.dismiss())
        popup.open()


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
    player_label = StringProperty("In VDL")
    player_values = ListProperty(["In VDL", "Ask every time", "In another app"])
    subtitle_mode_label = StringProperty("Ask me")
    subtitle_mode_values = ListProperty(list(SUB_MODE_KEYS))
    subtitle_langs_label = StringProperty("English, then Swahili")
    subtitle_langs_values = ListProperty(list(SUB_LANG_CHOICES))
    auto_captions = BooleanProperty(True)
    library_query = StringProperty("")
    library_category = StringProperty("All")
    library_space = NumericProperty(-1)     # -1: every Space
    continue_count = NumericProperty(0)
    library_collapsed = BooleanProperty(False)   # type filters + Continue Watching folded away
    wide = BooleanProperty(False)                # desktop / tablet: side navigation + details pane
    detail_key = StringProperty("")              # the download shown in the details pane
    detail_title = StringProperty("")
    detail_thumb = StringProperty("")
    detail_info = StringProperty("")
    has_history = BooleanProperty(False)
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
    is_android = BooleanProperty(core.IS_ANDROID)
    quality_values = ListProperty(list(QUALITY_LABELS))
    parallel_values = ListProperty(list(PARALLEL_LABELS))
    quality_label = StringProperty("Best available")
    parallel_label = StringProperty("3 at a time")

    def __init__(self, store, history=None, history_problem="", **kw):
        self.store = store
        self.history_problem = history_problem   # shown when the Library can't be opened
        self.history = history         # vdl_store.Store, or None when unavailable
        self.legacy_import = ""        # older downloads: "" not offered yet / "done" / "declined"
        self.has_history = history is not None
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
            self.player_label = PLAYER_LABELS.get(s.get("player", vdl_player.DEFAULT_PREFERENCE), "In VDL")
            self.subtitle_mode_label = SUB_MODE_LABELS.get(s.get("subtitles", subs.DEFAULT_MODE), "Ask me")
            if s.get("subtitle_languages") in SUB_LANG_CHOICES:
                self.subtitle_langs_label = s["subtitle_languages"]
            self.auto_captions = s.get("auto_captions", True)
            self.legacy_import = s.get("legacy_import", "")
        super().__init__(**kw)
        self.manager = None            # the batch new links are added to
        self.managers = []             # every batch whose downloads are still listed
        self.rows = {}                 # Activity row key -> (job, manager)
        self.library_items = {}        # Library row key -> history item / Job
        self._library_dirty = True
        self._sidecars = {}            # video path -> has subtitle files next to it (Library CC mark)
        self._hidden_subs = None       # subtitle files the user hid (read once per refresh)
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
        Clock.schedule_once(lambda dt: self.apply_player_results(), 1)
        self.thumbs = None
        if self.history is not None:
            self.thumbs = vdl_thumbs.Maker(
                self.history, os.path.join(App.get_running_app().user_data_dir, "library_thumbs"),
                on_change=self._thumbs_changed, network_ok=self._background_network_ok)
        Clock.schedule_once(lambda dt: self.refresh_spaces(), 0)
        if history_problem:
            Clock.schedule_once(lambda dt: self.say(history_problem, 12), 2)
        if self.history is not None and self.legacy_import in ("", "no-access"):
            Clock.schedule_once(lambda dt: self.find_older_downloads(), 4)
        self.collector = None
        self.subtitle_fetcher = None
        self._asked_subtitles = set()
        self._collect_dirty = True
        self.collect_items = {}
        if self.history is not None:
            # Collect: links waiting for a preview / decision, read in the background
            self.collector = vdl_collect.Collector(
                self.history, os.path.join(App.get_running_app().user_data_dir, "thumbs"),
                on_change=self._mark_collect_dirty).start()
            self.subtitle_fetcher = subs.Fetcher(self.history, self._subtitle_prefs,
                                                 on_done=self._subtitles_done,
                                                 network_ok=self._background_network_ok)
        if self.history is not None:
            # starts downloads again after a temporary error / when the connection is back
            self.scheduler = core.Scheduler(self.history, self._submit,
                                            wifi_only=lambda: self.wifi_only).start()
            self.service.ensure_running()
        self._loading = False
        self._update = None
        self._update_busy = False
        self._update_file = None
        self._pending_install = None
        self._update_watch = None
        if core.IS_ANDROID:                    # files of an update that already happened
            vdl_update.clean(os.path.join(App.get_running_app().user_data_dir, "updates"))
        Clock.schedule_interval(self._refresh, 0.5)
        threading.Thread(target=self._check_update, daemon=True).start()
        Window.bind(size=lambda *a: self._check_wide())
        Clock.schedule_once(lambda dt: self._check_wide(), 0)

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
                       notify=self.notify, share_starts=self.share_starts,
                       player=PLAYER_KEYS.get(self.player_label, vdl_player.DEFAULT_PREFERENCE),
                       subtitles=self.subtitle_mode, subtitle_languages=self.subtitle_langs_label,
                       auto_captions=self.auto_captions, legacy_import=self.legacy_import)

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
        if core.IS_ANDROID and info.get("asset"):
            self.update_text = f"Update available: VDL {info['version']}  -  tap to update"
        else:
            self.update_text = f"Update available: v{info['version']}  -  tap to download"

    def _updates_dir(self):
        return os.path.join(App.get_running_app().user_data_dir, "updates")

    def open_update(self):
        """Tap on the update bar. Android: download, check and install inside VDL
        (v2.8); desktop: the release page."""
        info = self._update
        if not info:
            return
        if not core.IS_ANDROID or not info.get("asset") or "updater" not in _JAVA:
            open_url(info.get("apk_url") or info["page_url"])
            return
        if self._update_busy:
            return
        ready = getattr(self, "_update_file", None)
        if ready and os.path.exists(ready):
            self._install_update(ready)               # already downloaded and checked
            return
        self._update_busy = True
        self.update_text = f"Downloading VDL {info['version']}..."
        threading.Thread(target=self._download_update, args=(info,), daemon=True).start()

    def _download_update(self, info):                 # background thread
        last = [0]

        def progress(done, total):
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                self._update_progress(info["version"], pct, done)
        try:
            path = vdl_update.download(info["asset"], self._updates_dir(), info["version"], progress=progress)
        except vdl_update.UpdateError as e:
            self._update_failed(str(e))
            return
        except Exception as e:
            print("VDL: update download:", repr(e))
            self._update_failed("The update could not be downloaded - try again")
            return
        self._update_downloaded(path)

    @mainthread
    def _update_progress(self, version, pct, done):
        self.update_text = (f"Downloading VDL {version}...  {pct}%" if pct
                            else f"Downloading VDL {version}...  {core.human_size(done)}")

    @mainthread
    def _update_failed(self, reason):
        self._update_busy = False
        self.say(reason, 8)
        if self._update:
            self._show_update(self._update)

    @mainthread
    def _update_downloaded(self, path):
        self._update_busy = False
        self._update_file = path
        self._install_update(path)

    def _install_update(self, path):
        """Check it is VDL (package, signing key, newer) and hand it to Android."""
        updater, activity = _JAVA["updater"], _JAVA["activity"]
        reason = updater.check(activity, path)
        if reason:
            vdl_update.clean(self._updates_dir())
            self._update_file = None
            self._update_failed(reason)
            return
        if not updater.canInstall(activity):
            self._pending_install = path
            self._sheet("Allow VDL to install its updates", [
                ("Open settings", lambda: updater.openInstallSettings(activity), "primary"),
                ("Not now", lambda: self._show_update(self._update), "ghost")],
                note="Android asks once: turn on \"Allow from this source\" for VDL, then come back. "
                     "The update then installs over this VDL - your Library, history and settings stay.")
            self.update_text = "Update ready - allow installs for VDL, then come back"
            return
        self._pending_install = None
        self.update_text = "Installing the update - confirm with Update if Android asks"
        updater.install(activity, path)
        self._update_watch = Clock.schedule_interval(self._watch_install, 1)

    def _watch_install(self, dt):
        status = str(_JAVA["updater"].status or "")
        if status.startswith("failure"):
            Clock.unschedule(self._update_watch)
            reason = status.split(":", 1)[1] if ":" in status else ""
            self._update_failed("Update cancelled" if reason == "cancelled"
                                else "Android could not install the update" + (f" ({reason})" if reason else ""))
        elif status == "success":
            Clock.unschedule(self._update_watch)
            self.update_text = "Updated - please reopen VDL"

    def resume_update(self):
        """Back from Android's settings: install if VDL may now install apps."""
        path = getattr(self, "_pending_install", None)
        if path and os.path.exists(path) and _JAVA["updater"].canInstall(_JAVA["activity"]):
            self._install_update(path)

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
                try:                         # subtitles must never affect a finished download
                    self._subtitles_after_download(job)
                except Exception as e:
                    print("VDL: subtitles after download:", repr(e))
            if self.notify:
                notify_finished(job)

    # ----- subtitles
    @property
    def subtitle_mode(self):
        return SUB_MODE_KEYS.get(self.subtitle_mode_label, subs.DEFAULT_MODE)

    @property
    def subtitle_languages(self):
        return SUB_LANG_CHOICES.get(self.subtitle_langs_label, list(subs.DEFAULT_LANGUAGES))

    def _subtitle_prefs(self):                 # (read by the fetcher thread)
        return {"languages": self.subtitle_languages, "auto_captions": self.auto_captions}

    def request_subtitles(self, item_id, picks=None, asked=False):
        """Fetch source subtitles for a finished download (background)."""
        if self.subtitle_fetcher is None or item_id is None:
            return
        if asked:
            self._asked_subtitles.add(item_id)
        self.subtitle_fetcher.request(item_id, picks)

    def _subtitles_done(self, item_id, saved, problem):     # (fetcher thread)
        self._sidecars = {}
        self._library_dirty = True
        if item_id in self._asked_subtitles:
            self._asked_subtitles.discard(item_id)
            if problem:
                self._say_soon(f"Subtitles: {problem}")
            elif saved:
                self._say_soon("Subtitles added: " + ", ".join(subs.label(x["language"], x["kind"])
                                                              for x in saved))
            else:
                self._say_soon("No subtitles in your languages for this video")

    def _subtitles_after_download(self, job):  # (download thread)
        """Automatic mode, or the subtitles chosen on the Preview card."""
        try:
            item = self.history.get(job.item_id) if self.history and job.item_id else None
        except Exception:
            item = None
        if not item:
            return
        meta = item.get("meta") or {}
        if "want_subs" in meta:                 # chosen on the Preview card ([] = none)
            if meta["want_subs"]:
                self.request_subtitles(item["id"], meta["want_subs"])
        elif self.subtitle_mode == "auto":
            self.request_subtitles(item["id"])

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
            chip2 = self._subtitle_chip_text(meta) if meta.get("probed") and not meta.get("error") \
                and not meta.get("duplicate") else ""
            data.append({"key": key, "title": item.get("title") or item["url"], "sub": sub,
                         "sub_color": hexc(sub_color), "thumb": meta.get("thumb") or "",
                         "chip": chip, "chip_style": chip_style, "chip2": chip2,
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

    def _subtitle_options(self, meta):
        """[(label, [code, kind, translated])] the source offers, preferred languages first."""
        tracks = meta.get("subtitles") or {}
        langs = self.subtitle_languages
        order = lambda base: (langs.index(base) if base in langs else len(langs), base)  # noqa: E731
        out = []
        for base, code in sorted((tracks.get("uploader") or {}).items(), key=lambda kv: order(kv[0])):
            out.append((subs.label(base, "uploader"), [code, "uploader", False]))
        for base, code in sorted((tracks.get("auto") or {}).items(), key=lambda kv: order(kv[0])):
            out.append((subs.label(base, "auto"), [code, "auto", False]))
        for base in langs:                                   # translations: only your languages
            code = (tracks.get("translated") or {}).get(base)
            if code and base not in (tracks.get("uploader") or {}):
                out.append((subs.label(base, "auto", translated=True), [code, "auto", True]))
            code = (tracks.get("unsure") or {}).get(base)   # site doesn't say: offered, never automatic
            if code and base not in (tracks.get("uploader") or {}):
                out.append((subs.label(base, "auto", translated=None), [code, "auto", None]))
        return out

    def _subtitle_choice(self, meta):
        """What will be fetched for this card: an explicit choice, or Automatic mode's pick."""
        if "want_subs" in meta:
            return meta["want_subs"]
        if self.subtitle_mode == "auto":
            tracks = meta.get("subtitles") or {"uploader": {}, "auto": {}, "translated": {}}
            return [[c, k, False] for c, k in subs.choose(tracks, self.subtitle_languages,
                                                          allow_auto=self.auto_captions)]
        return []

    def _subtitle_chip_text(self, meta):
        if self.subtitle_mode == "never" or not self._subtitle_options(meta):
            return ""
        chosen = self._subtitle_choice(meta)
        if not chosen:
            return "Subtitles: off"
        names = [subs.label(subs.base_language(c), k, translated=bool(t)).replace(" (from None)", "")
                 for c, k, t in chosen]
        return "CC: " + ", ".join(n.replace(" (subtitles)", "") for n in names)

    def collect_subtitle_chip(self, key, row):
        item = self.collect_items.get(key)
        if item is None or self.collector is None:
            return
        meta = item.get("meta") or {}
        from kivy.uix.dropdown import DropDown
        dropdown = DropDown(auto_width=False, width=dp(260))
        chosen = self._subtitle_choice(meta)
        for text, pick in [("No subtitles", None)] + self._subtitle_options(meta):
            button = ui.FlatButton(text=text, size_hint_y=None, height=dp(44), font_size="13sp")
            selected = (pick is None and not chosen) or (pick is not None and pick in chosen)
            button.style = "primary" if selected else "ghost"
            button.bind(on_release=lambda b, p=pick: (self._set_subtitle_choice(item, p), dropdown.dismiss()))
            dropdown.add_widget(button)
        anchor = [c for c in row.walk(restrict=True) if isinstance(c, ui.FlatButton) and c.text == row.chip2]
        dropdown.open(anchor[0] if anchor else row)

    def _set_subtitle_choice(self, item, pick):
        meta = dict(item.get("meta") or {}, want_subs=[pick] if pick else [])
        try:
            self.history.update(item["id"], meta=meta)
        except Exception as e:
            print("VDL: could not save the subtitle choice:", e)
        self._mark_collect_dirty()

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
        if key.startswith("lib:") and self.wide and isinstance(self.library_items.get(key), dict) \
                and not getattr(self, "_details_popup", False):
            self.show_detail(key)
            return
        if key.startswith("lib:"):
            entry = self.library_items.get(key)
            job = core.Job.from_item(entry) if isinstance(entry, dict) else entry
            if job is not None:
                actions = []
                if job.filepath and job.status == core.DONE:
                    first = "Play" if vdl_player.can_play_in_vdl(job.filepath) else "Open"
                    actions += [first, "Share" if core.IS_ANDROID else "Folder"]
                    if first == "Play" and core.IS_ANDROID:
                        actions.insert(1, "Open with")
                actions.append("More" if isinstance(entry, dict) else "Remove")
                self.show_job_details(job, actions=[(a, lambda a=a: self.library_action(key, a))
                                                    for a in actions])
        else:
            job = self.rows.get(key, (None, None))[0]
            if job is not None:
                self.show_job_details(job)

    def show_full_details(self, key):
        self._details_popup = True
        try:
            self.row_details(key)
        finally:
            self._details_popup = False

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
        self.library_collapsed = False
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
            if action == "Play":
                self.play(entry)
            elif action == "Play from start":
                self.play(entry, from_start=True)
            elif action in ("Open", "Open with"):
                vdl_files.open_file(path)
            elif action == "Share":
                vdl_files.share_file(path)
            elif action == "Folder":
                vdl_files.show_in_folder(path)
            elif action == "Remove":
                self._remove_from_library(entry)
            elif action == "More":
                self.item_menu(key)
        except vdl_files.FileProblem as e:
            self.say(str(e))
            if "deleted or moved" in str(e):
                self._mark_missing(entry)
        except Exception as e:
            print("VDL: could not open the file:", e)
            self.say("Could not open the file")

    # ----- playing downloads (vdl_player)
    def play(self, entry, from_start=False, choice=None):
        """Play a download: VDL's player, another app or (desktop) the default player."""
        item = entry if isinstance(entry, dict) else None
        path = item.get("file_path") if item else entry.filepath
        target = vdl_files.main_file(path) if path else None
        if not target or not os.path.exists(target):
            raise vdl_files.FileProblem("The file was deleted or moved")
        preference = choice or PLAYER_KEYS.get(self.player_label, vdl_player.DEFAULT_PREFERENCE)
        if not core.IS_ANDROID or not vdl_player.can_play_in_vdl(target) or item is None \
                or self.history is None:
            vdl_player.play_elsewhere(target)       # desktop / not audio-video / no history
            return
        if preference == "external":
            vdl_player.play_elsewhere(target)
        elif preference == "ask":
            self._ask_player(entry, from_start)
        else:
            self._play_in_vdl(item, target, from_start)

    def _play_in_vdl(self, item, target, from_start=False):
        start, choice = 0, ""
        try:
            pb = self.history.get_playback(item["id"])
            if pb:
                choice = pb.get("subtitle") or ""
                if from_start:
                    self.history.restart_playback(item["id"])
                elif not pb.get("finished"):
                    start = pb.get("position_ms") or 0
        except Exception as e:
            print("VDL: could not read the playback position:", e)
        vdl_player.play_in_vdl(item["id"], target, title=item.get("title"), start_ms=start,
                               subtitles=self._subtitles_for(item, target),
                               lang=self._preferred_subtitle_language(), subtitle_choice=choice)

    def _subtitles_for(self, item, target):
        """Subtitle files to offer in the player, labelled by where they came from."""
        try:
            rows = self.history.item_subtitles(item["id"])
        except Exception as e:
            print("VDL: could not read subtitles:", e)
            rows = []
        return subs.subtitles_for_player(rows, target, site=item.get("site"))

    def _preferred_subtitle_language(self):
        return self.subtitle_languages[0] if self.subtitle_languages else ""

    def _ask_player(self, entry, from_start):
        title = entry.get("title") if isinstance(entry, dict) else getattr(entry, "title", "")
        self._sheet(title or "Play", [
            ("Play in VDL", lambda: self._play_safely(entry, from_start, "vdl"), "primary"),
            ("Open with another app", lambda: self._play_safely(entry, from_start, "external"), "ghost")])

    def _play_safely(self, entry, from_start, choice):
        try:
            self.play(entry, from_start=from_start, choice=choice)
        except vdl_files.FileProblem as e:
            self.say(str(e))
        except Exception as e:
            print("VDL: could not play:", e)
            self.say("Could not play this file")

    def apply_player_results(self):
        """Positions etc. the player screen left behind (called when VDL comes back)."""
        if self.history is None:
            return
        try:
            folder = vdl_player.hand_back_dir(App.get_running_app().user_data_dir)
            if vdl_player.apply_hand_backs(self.history, folder):
                self._library_dirty = True
        except Exception as e:
            print("VDL: could not save playback positions:", e)

    def _remove_from_library(self, entry):
        """Removes the entry from VDL's list only - the file itself is kept."""
        if isinstance(entry, dict):
            try:
                self.history.remove_from_library(entry["id"])   # (remembered: never offered again)
            except Exception as e:
                print("VDL: could not update history:", e)
            picture = vdl_thumbs.usable(entry.get("library_thumb"))
            if picture:                     # VDL's own small picture (never the download)
                try:
                    os.remove(picture)
                except OSError:
                    pass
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
            space = self.library_space if self.library_space >= 0 else None
            try:
                return (self.history.library(query, category, space_id=space),
                        self.history.library_counts(space_id=space))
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
        self.refresh_spaces()                   # counts change as downloads finish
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
                thumb = vdl_thumbs.usable(entry.get("library_thumb"))
                pos, dur = entry.get("position_ms") or 0, entry.get("duration_ms") or 0
                progress = min(1.0, pos / dur) if pos and dur and not entry.get("finished") else 0
                cc = bool(entry.get("has_subtitles")) or self._has_sidecars(entry)
            else:
                key, title = f"lib:j{id(entry)}", entry.title
                size, missing, when, site = entry.total or 0, False, entry.finished, entry.site
                skipped = entry.status == core.SKIPPED
                has_file = bool(entry.filepath)
                thumb, progress, cc = "", 0, False
            self.library_items[key] = entry
            total += size if not missing else 0
            parts = (["CC"] if cc and not missing else []) + ([site] if site else [])
            if missing:
                parts.append("file was deleted or moved")
            elif skipped:
                parts.append("already downloaded before")
            elif size:
                parts.append(core.human_size(size))
            if when:
                parts.append(time.strftime("%d %b %Y, %H:%M", time.localtime(when)))
            more = "More" if isinstance(entry, dict) else ("" if missing or not has_file else
                                                           "Share" if core.IS_ANDROID else "Folder")
            if missing or not has_file:
                actions = ("Remove", "ghost", more if more == "More" else "", "ghost")
            else:
                path = entry.get("file_path") if isinstance(entry, dict) else entry.filepath
                first = "Play" if vdl_player.can_play_in_vdl(path) else "Open"
                actions = (first, "primary", more, "ghost")
            data.append({"key": key, "title": title, "sub": "  -  ".join(parts), "missing": missing,
                         "thumb": thumb, "progress": progress, "icon": "library",
                         "selected": self.wide and key == self.detail_key,
                         "action": actions[0], "action_style": actions[1],
                         "action2": actions[2], "action2_style": actions[3]})
        if self.thumbs is not None:
            self.thumbs.want([e for e in entries if isinstance(e, dict) and e["state"] == vdl_store.DONE])
        self._refresh_continue()
        self.library_data = data
        if self.detail_key:                         # details pane follows removals / changes
            if self.detail_key in self.library_items and self.wide:
                entry = self.library_items[self.detail_key]
                self.detail_title = entry.get("title") or entry.get("url") or ""
                self.detail_thumb = vdl_thumbs.usable(entry.get("library_thumb"))
                self.detail_info = self._detail_info(entry)
            elif self.detail_key not in self.library_items:
                self.clear_detail()
        n = len(data)
        filtered = (bool(self.library_query.strip()) or self.library_category != "All"
                    or self.library_space >= 0)
        self.library_summary = (f"{n} {'found' if filtered else 'download' + ('s' if n != 1 else '')}"
                                + (f"  -  {core.human_size(total)}" if total else "") if n else "")
        self.library_empty = ("Nothing matches - try other words or All." if filtered else
                              self.history_problem or "Finished downloads appear here.")


    # ----- Library pictures, Continue Watching, Spaces (v2.7)
    def _background_network_ok(self):             # (picture / subtitle threads)
        """Pictures and subtitles follow the Wi-Fi only setting, like downloads."""
        try:
            return vdl_net.network_state().allows(self.wifi_only)
        except Exception:
            return not self.wifi_only

    def _thumbs_changed(self):                    # (picture thread)
        self._library_dirty = True

    def _refresh_continue(self):
        strip = self.ids.get("continue_strip")
        if strip is None:
            return
        strip.clear_widgets()
        rows = []
        unfiltered = not self.library_query.strip() and self.library_category == "All" \
            and self.library_space < 0
        if self.history is not None and unfiltered:
            try:
                rows = [r for r in self.history.continue_watching(10)
                        if r.get("file_path") and os.path.exists(vdl_files.main_file(r["file_path"]) or "")]
            except Exception as e:
                print("VDL: could not read Continue Watching:", e)
        for r in rows:
            pos, dur = r.get("position_ms") or 0, r.get("duration_ms") or 0
            left = max(0, (dur - pos) // 1000) if dur else 0
            sub = (f"{left // 60} min left" if left >= 60 else f"{left} s left") if dur else ""
            strip.add_widget(ui.ContinueCard(key=f"lib:{r['id']}", title=r.get("title") or "",
                                             sub=sub, thumb=vdl_thumbs.usable(r.get("library_thumb")),
                                             progress=min(1.0, pos / dur) if dur else 0))
            self.library_items[f"lib:{r['id']}"] = r
        self.continue_count = len(rows)

    def _has_sidecars(self, entry):
        path = entry.get("file_path")
        if not path or entry.get("category") != "Video" or entry["state"] != vdl_store.DONE:
            return False
        if path not in self._sidecars:
            try:
                if self._hidden_subs is None:
                    self._hidden_subs = self.history.hidden_subtitle_paths() if self.history else set()
                found = subs.find_sidecars(vdl_files.main_file(path) or path)
                self._sidecars[path] = any(os.path.abspath(f["path"]) not in self._hidden_subs for f in found)
            except Exception:
                self._sidecars[path] = False
        return self._sidecars[path]

    def library_scrolled(self, view):
        """Fold the type filters and Continue Watching away while scrolling down the
        list; bring them back at the top (the gap keeps it from flickering)."""
        long_list = view.children and view.children[0].height > view.height + dp(40)
        if not long_list or view.scroll_y >= 0.995:
            self.library_collapsed = False
        elif view.scroll_y < 0.9:
            self.library_collapsed = True

    def continue_play(self, key):
        entry = self.library_items.get(key)
        if entry is not None:
            self._play_safely(entry, False, None)

    def refresh_spaces(self):
        """The Space chips: All, each Space (with how many downloads), Edit."""
        box = self.ids.get("space_chips")
        if box is None or self.history is None:
            return
        try:
            spaces = self.history.spaces()
        except Exception as e:
            print("VDL: could not read Spaces:", e)
            spaces = []
        if self.library_space >= 0 and all(sp["id"] != self.library_space for sp in spaces):
            self.library_space = -1
        box.clear_widgets()
        chips = [("All", -1)] + [(f"{sp['name']}  {sp['count']}" if sp["count"] else sp["name"], sp["id"])
                                 for sp in spaces]
        for text, space_id in chips:
            chip = ui.SpaceChip(text=text, space_id=space_id, font_size="12sp", size_hint_x=None)
            chip.style = "primary" if space_id == self.library_space else "ghost"
            chip.bind(texture_size=lambda c, v: setattr(c, "width", v[0] + dp(24)))
            chip.bind(on_release=lambda c: self.set_library_space(c.space_id))
            box.add_widget(chip)
        edit = ui.FlatButton(text="Edit Spaces", font_size="12sp", size_hint_x=None)
        edit.bind(texture_size=lambda c, v: setattr(c, "width", v[0] + dp(24)))
        edit.bind(on_release=lambda c: self.manage_spaces())
        box.add_widget(edit)

    def set_library_space(self, space_id):
        self.library_space = space_id
        self._search_now()

    def _library_changed(self):
        self._search_now()

    # small dialogs shared by the Library menus
    def _sheet(self, title, buttons, note="", on_dismiss=None):
        """A list of choices. buttons: [(text, callback, style)] - style 'primary'/'ghost'/'' (label).
        on_dismiss: called when the sheet is closed without choosing anything."""
        from kivy.uix.label import Label
        from kivy.uix.scrollview import ScrollView
        sheet = ModalView(size_hint=(0.92, None), background="", background_color=hexc(ui.SURFACE),
                          overlay_color=(0, 0, 0, 0.7))
        chosen = []
        if on_dismiss:
            sheet.bind(on_dismiss=lambda *a: None if chosen else on_dismiss())
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(16), size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        if title:
            head = Label(text=title, bold=True, font_size="15sp", color=hexc(ui.WHITE), size_hint_y=None,
                         height=dp(32), halign="left", valign="middle", shorten=True)
            head.bind(size=lambda w, v: setattr(w, "text_size", v))
            box.add_widget(head)
        if note:
            info = Label(text=note, font_size="12sp", color=hexc(ui.MUTED), size_hint_y=None,
                         halign="left", valign="top")
            info.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                      texture_size=lambda w, v: setattr(w, "height", v[1]))
            box.add_widget(info)
        for text, callback, style in buttons:
            if callback is None:
                label = Label(text=text, font_size="13sp", color=hexc(ui.SILVER), size_hint_y=None,
                              height=dp(28), halign="left", valign="middle", shorten=True)
                label.bind(size=lambda w, v: setattr(w, "text_size", v))
                box.add_widget(label)
                continue
            button = ui.FlatButton(text=text, size_hint_y=None, height=dp(48), font_size="14sp")
            button.style = style or "ghost"
            button.bind(on_release=lambda b, cb=callback: (chosen.append(1), sheet.dismiss(), cb()))
            box.add_widget(button)
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(box)
        sheet.add_widget(scroll)
        sheet.height = min(Window.height * 0.85, box.height + dp(4)) if box.height else dp(300)
        box.bind(height=lambda w, v: setattr(sheet, "height", min(Window.height * 0.85, v + dp(4))))
        sheet.open()
        return sheet

    def _ask_text(self, title, text, ok_label, on_ok):
        from kivy.uix.textinput import TextInput
        sheet = ModalView(size_hint=(0.92, None), height=dp(176), background="",
                          background_color=hexc(ui.SURFACE), overlay_color=(0, 0, 0, 0.7))
        box = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        from kivy.uix.label import Label
        head = Label(text=title, bold=True, font_size="15sp", color=hexc(ui.WHITE), size_hint_y=None,
                     height=dp(28), halign="left", valign="middle")
        head.bind(size=lambda w, v: setattr(w, "text_size", v))
        field = TextInput(text=text, multiline=False, size_hint_y=None, height=dp(44), font_size="15sp",
                          background_normal="", background_active="", background_color=hexc(ui.LINE),
                          foreground_color=hexc(ui.WHITE), cursor_color=hexc(ui.SILVER),
                          padding=(dp(12), dp(11)))
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel = ui.FlatButton(text="Cancel")
        ok = ui.FlatButton(text=ok_label)
        ok.style = "primary"

        def done(*_):
            sheet.dismiss()
            on_ok(field.text)
        cancel.bind(on_release=lambda b: sheet.dismiss())
        ok.bind(on_release=done)
        field.bind(on_text_validate=done)
        row.add_widget(cancel)
        row.add_widget(ok)
        for w in (head, field, row):
            box.add_widget(w)
        sheet.add_widget(box)
        sheet.open()
        Clock.schedule_once(lambda dt: setattr(field, "focus", True), 0.2)

    def _confirm(self, title, note, ok_label, on_ok):
        self._sheet(title, [(ok_label, on_ok, "primary"), ("Cancel", lambda: None, "ghost")], note=note)

    # Spaces: create, rename, delete (downloads and files always stay)
    def manage_spaces(self):
        if self.history is None:
            return
        try:
            spaces = self.history.spaces()
        except Exception as e:
            print("VDL: could not read Spaces:", e)
            return
        buttons = [("New Space", self._new_space, "primary")]
        for sp in spaces:
            buttons.append((sp["name"], lambda sp=sp: self._space_options(sp), "ghost"))
        self._sheet("Spaces", buttons,
                    note="Group downloads your way. A download can be in several Spaces; "
                         "deleting a Space never deletes downloads or files.")

    def _new_space(self, then=None):
        def create(name):
            try:
                space_id = self.history.create_space(name)
            except vdl_store.StoreError as e:
                self.say(str(e).capitalize())
                return
            self._library_changed()
            if then:
                then(space_id)
        self._ask_text("New Space", "", "Create", create)

    def _space_options(self, sp):
        self._sheet(sp["name"], [
            ("Rename", lambda: self._rename_space(sp), "ghost"),
            ("Delete", lambda: self._delete_space(sp), "ghost"),
            ("Back", self.manage_spaces, "ghost")])

    def _rename_space(self, sp):
        def rename(name):
            try:
                self.history.rename_space(sp["id"], name)
            except vdl_store.StoreError as e:
                self.say(str(e).capitalize())
                return
            self._library_changed()
        self._ask_text("Rename Space", sp["name"], "Rename", rename)

    def _delete_space(self, sp):
        n = sp.get("count") or 0
        note = (f"Its {n} download{'s' if n != 1 else ''} stay{'s' if n == 1 else ''} in your Library "
                "and the files are not touched." if n else "It is empty. Your files are not touched.")

        def delete():
            try:
                self.history.delete_space(sp["id"])
            except Exception as e:
                print("VDL: could not delete the Space:", e)
                return
            self.say(f"Space \"{sp['name']}\" deleted")
            self._library_changed()
        self._confirm(f"Delete \"{sp['name']}\"?", note, "Delete Space", delete)

    # one download: the More menu
    def _item_actions(self, key, entry, with_play=False):
        """The actions for one download: the More menu (phones) and the details pane share them."""
        path = entry.get("file_path")
        target = vdl_files.main_file(path) if path else None
        exists = bool(target and os.path.exists(target))
        playable = exists and vdl_player.can_play_in_vdl(target)
        buttons = []
        if with_play and exists:
            buttons.append(("Play" if playable else "Open", lambda: self._act(key, "Play" if playable else "Open"),
                            "primary"))
        if playable:
            try:
                pb = self.history.get_playback(entry["id"]) or {}
            except Exception:
                pb = {}
            if pb.get("position_ms"):
                buttons.append(("Play from the beginning", lambda: self._act(key, "Play from start"), "ghost"))
            if core.IS_ANDROID:
                buttons.append(("Open with another app", lambda: self._act(key, "Open with"), "ghost"))
        if exists:
            buttons.append(("Share" if core.IS_ANDROID else "Show in folder",
                            lambda: self._act(key, "Share" if core.IS_ANDROID else "Folder"), "ghost"))
        if playable and entry.get("category") != "Audio":
            buttons.append(("Subtitles", lambda: self.subtitles_menu(key), "ghost"))
        buttons.append(("Spaces", lambda: self.item_spaces_menu(key), "ghost"))
        if not with_play:
            buttons.append(("Details", lambda: self.row_details(key), "ghost"))
        buttons.append(("Remove from Library", lambda: self._confirm(
            "Remove from the Library?", "The file itself is kept.", "Remove",
            lambda: self._act(key, "Remove")), "ghost"))
        return buttons

    def item_menu(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            return
        if self.wide:
            self.show_detail(key)
            return
        self._sheet(entry.get("title") or "Download", self._item_actions(key, entry))

    # ----- wide windows (desktop, tablets): side navigation + details pane
    WIDE_DP = 900

    def _check_wide(self):
        wide = Window.width >= dp(self.WIDE_DP)
        if wide != self.wide:
            self.wide = wide
            self._library_dirty = True

    def show_detail(self, key):
        """Show one download in the details pane (wide windows)."""
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            self.clear_detail()
            return
        self.detail_key = key
        self.detail_title = entry.get("title") or entry.get("url") or ""
        self.detail_thumb = vdl_thumbs.usable(entry.get("library_thumb"))
        self.detail_info = self._detail_info(entry)
        box = self.ids.detail_pane.ids.detail_actions
        box.clear_widgets()
        for text, callback, style in self._item_actions(key, entry, with_play=True):
            button = ui.FlatButton(text=text, size_hint_y=None, height=dp(42), font_size="14sp")
            button.style = style or "ghost"
            button.bind(on_release=lambda b, cb=callback: cb())
            box.add_widget(button)
        self._library_dirty = True                  # (row highlight)

    def clear_detail(self):
        self.detail_key = self.detail_title = self.detail_thumb = self.detail_info = ""
        try:
            self.ids.detail_pane.ids.detail_actions.clear_widgets()
        except Exception:
            pass

    def _detail_info(self, entry):
        from kivy.utils import escape_markup as esc
        lines = []
        site = entry.get("site") or ""
        size = entry.get("bytes_total") or 0
        when = entry.get("finished_at")
        head = [x for x in (site, core.human_size(size) if size else "",
                            time.strftime("%d %b %Y, %H:%M", time.localtime(when)) if when else "") if x]
        if head:
            lines.append("  -  ".join(esc(x) for x in head))
        pos, dur = entry.get("position_ms") or 0, entry.get("duration_ms") or 0
        if pos and dur and not entry.get("finished"):
            lines.append(f"Watched {int(pos / 1000) // 60}:{int(pos / 1000) % 60:02d} of "
                         f"{int(dur / 1000) // 60}:{int(dur / 1000) % 60:02d}")
        try:
            spaces = {sp["id"]: sp["name"] for sp in self.history.spaces()}
            names = [spaces[i] for i in self.history.item_spaces(entry["id"]) if i in spaces]
            if names:
                lines.append("Spaces: " + ", ".join(esc(n) for n in names))
        except Exception:
            pass
        if entry.get("has_subtitles") or self._has_sidecars(entry):
            lines.append("Subtitles available")
        if entry["state"] == vdl_store.MISSING:
            lines.append("[color=#e08080]The file was deleted or moved[/color]")
        elif entry.get("file_path"):
            lines.append(f"[size=12sp]{esc(entry['file_path'])}[/size]")
        return "\n".join(lines)

    def _act(self, key, action):
        self.library_action(key, action)

    def item_spaces_menu(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict) or self.history is None:
            return
        try:
            spaces, inside = self.history.spaces(), self.history.item_spaces(entry["id"])
        except Exception as e:
            print("VDL: could not read Spaces:", e)
            return
        current = self.library_space if self.library_space in inside else None
        buttons = []
        for sp in spaces:
            if sp["id"] in inside:
                buttons.append((f"In {sp['name']}  -  tap to remove",
                                lambda sp=sp: self._space_change(entry, "remove", sp), "primary"))
            elif current is not None:
                buttons.append((f"Move to {sp['name']}",
                                lambda sp=sp: self._space_change(entry, "move", sp, current), "ghost"))
            else:
                buttons.append((f"Add to {sp['name']}",
                                lambda sp=sp: self._space_change(entry, "add", sp), "ghost"))
        if current is not None:
            others = [sp for sp in spaces if sp["id"] not in inside]
            if others:
                buttons.append(("Add to another Space instead of moving",
                                lambda: self._space_add_only(entry, others), "ghost"))
        buttons.append(("New Space", lambda: self._new_space(
            then=lambda sid: self._space_change(entry, "add", {"id": sid, "name": "the new Space"})), "ghost"))
        self._sheet("Spaces", buttons)

    def _space_add_only(self, entry, others):
        self._sheet("Add to", [(sp["name"], lambda sp=sp: self._space_change(entry, "add", sp), "ghost")
                               for sp in others])

    def _space_change(self, entry, how, sp, from_id=None):
        try:
            if how == "add":
                self.history.add_to_space(entry["id"], sp["id"])
                self.say(f"Added to {sp['name']}")
            elif how == "remove":
                self.history.remove_from_space(entry["id"], sp["id"])
                self.say(f"Removed from {sp['name']} (still in your Library)")
            else:
                self.history.move_to_space(entry["id"], from_id, sp["id"])
                self.say(f"Moved to {sp['name']}")
        except Exception as e:
            print("VDL: could not change Spaces:", e)
            self.say("Could not change Spaces")
            return
        self._library_changed()

    # subtitles of one download
    def subtitles_menu(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict) or self.history is None:
            return
        target = vdl_files.main_file(entry.get("file_path") or "")
        try:
            rows = self.history.item_subtitles(entry["id"])
        except Exception:
            rows = []
        ids = {os.path.abspath(r["path"]): r["id"] for r in rows if r.get("path")}
        have = subs.subtitles_for_player(rows, target, site=entry.get("site"))
        buttons = [((f"Delete  {s['label']}" if s["vdl_file"] else f"Hide  {s['label']}"),
                    lambda s=s: self._remove_subtitle(entry, s, ids), "ghost") for s in have]
        url = entry.get("url") or ""
        if self.subtitle_fetcher is not None and url.startswith(("http://", "https://")):
            buttons.append(("Get from the source", lambda: self._subtitles_from_source(key), "primary"))
        buttons.append(("Pick a subtitle file", lambda: self.pick_subtitle_file(key), "ghost"))
        note = ("No subtitles yet." if not have else
                "Subtitles marked \"automatic captions\" or \"machine-translated\" are made by a computer "
                "and can contain mistakes.")
        self._sheet("Subtitles", buttons, note=note)

    def _remove_subtitle(self, entry, sub, ids):
        """VDL's own subtitle files are deleted; a file the user put there is only hidden."""
        own = sub["vdl_file"]

        def remove():
            try:
                if own:
                    sub_id = ids.get(os.path.abspath(sub["path"]))
                    if sub_id is not None:
                        self.history.remove_subtitle(sub_id)
                    try:
                        os.remove(sub["path"])
                    except FileNotFoundError:
                        pass
                else:
                    self.history.hide_subtitle(entry["id"], sub["path"])
            except Exception as e:
                print("VDL: could not remove the subtitle:", repr(e))
                self.say("Could not remove the subtitle - please try again")
                return
            self.say("Subtitle deleted" if own else "Subtitle hidden - your file is kept")
            self._sidecars, self._hidden_subs = {}, None
            self._search_now()
        if own:
            self._confirm(f"Delete {sub['label']}?", "VDL saved this subtitle file next to the video, "
                          "so it is deleted. The video is not touched.", "Delete", remove)
        else:
            self._confirm(f"Hide {sub['label']}?", "This subtitle file was put next to the video by you "
                          "or another app. VDL stops offering it, but the file itself is kept.", "Hide", remove)

    def _subtitles_from_source(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            return
        options = self._subtitle_options(entry.get("meta") or {})
        if not options:                       # not read yet: your languages, by your settings
            self.request_subtitles(entry["id"], None, asked=True)
            self.say("Looking for subtitles in your languages...")
            return
        buttons = [(text, lambda p=pick: (self.request_subtitles(entry["id"], [p], asked=True),
                                          self.say("Getting subtitles...")), "ghost")
                   for text, pick in options]
        self._sheet("Get subtitles", buttons)

    def pick_subtitle_file(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            return
        if core.IS_ANDROID:
            vdl_files.pick_file(lambda path, name, problem=None:
                                self.say(problem) if problem else self._subtitle_file_picked(key, path, name))
        else:
            self._desktop_pick(lambda path: self._subtitle_file_picked(key, path, os.path.basename(path)))

    def _desktop_pick(self, on_pick):
        from kivy.uix.filechooser import FileChooserListView
        sheet = ModalView(size_hint=(0.92, 0.85), background="", background_color=hexc(ui.SURFACE),
                          overlay_color=(0, 0, 0, 0.7))
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(12))
        chooser = FileChooserListView(path=os.path.expanduser("~"),
                                      filters=["*" + e for e in sorted(subs.SUB_EXTS)])
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel, ok = ui.FlatButton(text="Cancel"), ui.FlatButton(text="Use this file")
        ok.style = "primary"
        cancel.bind(on_release=lambda b: sheet.dismiss())
        ok.bind(on_release=lambda b: chooser.selection and (sheet.dismiss(), on_pick(chooser.selection[0])))
        row.add_widget(cancel)
        row.add_widget(ok)
        box.add_widget(chooser)
        box.add_widget(row)
        sheet.add_widget(box)
        sheet.open()

    def _subtitle_file_picked(self, key, path, name):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict) or not path:
            return
        language, sure = subs.language_from_name(name or "")
        if sure:
            self._attach_subtitle_file(entry, path, language)
            return
        # not sure which language: ask, with any likely answer first (never attach a guess)
        choices = list(dict.fromkeys(([language] if language else []) + self.subtitle_languages
                                     + ["en", "sw", "fr", "ar", "es"]))
        buttons = [(subs.language_name(c), lambda c=c: self._attach_subtitle_file(entry, path, c),
                    "primary" if c == language else "ghost") for c in choices]
        buttons.append(("Not sure", lambda: self._attach_subtitle_file(entry, path, None), "ghost"))
        self._sheet("Which language is this subtitle?", buttons, note=name or "",
                    on_dismiss=lambda: self._discard_picked(path))

    def _discard_picked(self, path):
        """VDL's temporary copy of a picked file (Android) - removed when not used."""
        vdl_files.discard_picked(path)

    def _attach_subtitle_file(self, entry, path, language):
        video = vdl_files.main_file(entry.get("file_path") or "")
        try:
            new = subs.import_file(path, video, language)
            self.history.add_subtitle(entry["id"], new, "file", language,
                                      os.path.splitext(new)[1].lstrip(".").lower(), match="manual")
        except ValueError as e:
            self.say(str(e))
            return
        except Exception as e:
            print("VDL: could not add the subtitle file:", e)
            self.say("Could not add the subtitle file")
            return
        finally:
            vdl_files.discard_picked(path)        # VDL's temporary copy of the picked file (Android)
        self.say("Subtitle added: " + subs.label(language, "file"))
        self._sidecars = {}
        self._search_now()


    # ----- older downloads (files in VDL's folders that are not in the Library; v2.7)
    def _archive_file(self):
        if core.IS_ANDROID:
            return os.path.join(App.get_running_app().user_data_dir, "aria2", ".downloaded.txt")
        return os.path.join(self.folder, ".downloaded.txt")

    def _download_folders(self):
        """
        Where VDL saves now, plus (Android) Download/VDL when VDL saves somewhere
        else - which happens when Download/VDL belongs to an earlier installation.
        -> (folders, the Download/VDL folder VDL can't use or None)
        """
        folders, foreign = [self.folder], None
        if core.IS_ANDROID:
            try:
                public = android_public_dir()
            except Exception:
                public = None
            if public and os.path.abspath(public) != os.path.abspath(self.folder):
                folders.append(public)
                if os.path.isdir(public):
                    foreign = public
        return folders, foreign

    def find_older_downloads(self, asked=False):
        """Look in the background; offered once on its own, or whenever asked from Settings."""
        if self.history is None:
            return
        folders, foreign = self._download_folders()
        archive = self._archive_file()

        def work():
            try:
                result = vdl_legacy.scan(folders, self.history.known_paths(),
                                         self.history.removed_paths(), archive)
                problem = None
            except Exception as e:
                print("VDL: could not look for older downloads:", repr(e))
                result, problem = None, "failed"
            Clock.schedule_once(lambda dt: self._older_found(result, problem, foreign, asked), 0)
        if asked:
            self.say("Looking for downloads that are not in your Library...")
        threading.Thread(target=work, daemon=True).start()

    def _older_found(self, result, problem, foreign, asked):
        action, state = vdl_legacy.outcome(None if problem else result, self.legacy_import, asked, foreign)
        if state != self.legacy_import:
            self._set_legacy(state)
        if action == "offer":
            self._offer_older(result.found, bool(result.unreadable or result.failed or foreign))
        elif action == "explain":            # never "you have them all" when VDL couldn't look
            self._explain_no_access(result, foreign)
        elif action == "all-found":
            self.say("All the downloads VDL can find are already in your Library")
        elif action == "retry-later":        # (not marked done: tried again next time)
            self.say("VDL couldn't look through its download folder - please try again")

    def _explain_no_access(self, result, foreign):
        n = len(result.unreadable)
        what = (f"{n} file{'s' if n != 1 else ''} in Download/VDL" if n else "Files in Download/VDL")
        self._sheet("Some downloads can't be added", [("OK", lambda: None, "primary")],
                    note=f"{what} can't be opened by VDL - they were probably saved by an earlier "
                         "installation of VDL, and Android only lets an app open its own files. "
                         "Your files are safe. To watch them, open your phone's Files app and go to "
                         "Download > VDL." if core.IS_ANDROID else
                         f"{what.replace('Download/VDL', 'your download folder')} can't be opened by VDL "
                         "(no permission). Your files are safe.")

    def _offer_older(self, found, cannot_read):
        where = "Download/VDL" if core.IS_ANDROID else self.folder
        note = (f"VDL found {vdl_legacy.summary(found)} in {where} that "
                f"{'is' if len(found) == 1 else 'are'} not in your Library. Add them? Files stay "
                "where they are and are not changed. If you removed some of these from the Library "
                "with an older VDL, it can't tell - check the list first.")
        if cannot_read:
            note += " (Some other files there can't be opened by VDL - see Settings > Find older downloads.)"
        self._sheet("Downloads not in your Library", [
            ("Add to Library", lambda: self._import_older(found), "primary"),
            ("See the list", lambda: self._older_list(found), "ghost"),
            ("No thanks", self._decline_older, "ghost")], note=note)

    def _older_list(self, found):
        shown = found[:60]
        rows = [(f"{e['title']}  -  {core.human_size(e['size'])}" if e["size"] else e["title"], None, "")
                for e in shown]
        if len(found) > len(shown):
            rows.append((f"... and {len(found) - len(shown)} more", None, ""))
        rows += [("Add to Library", lambda: self._import_older(found), "primary"),
                 ("No thanks", self._decline_older, "ghost")]
        self._sheet(f"{len(found)} downloads not in your Library", rows)

    def _import_older(self, found):
        try:
            added = self.history.import_legacy(found)
        except Exception as e:
            print("VDL: could not add older downloads:", e)
            self.say("Could not add the downloads - please try again")
            return
        self._set_legacy("done")
        self.say(f"Added {added} download{'s' if added != 1 else ''} to your Library")
        self._search_now()

    def _decline_older(self):
        self._set_legacy("declined")
        self.say("OK - you can add them later in Settings")

    def _set_legacy(self, value):
        self.legacy_import = value
        self.save_settings()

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
    """
    The history database, after start-up recovery -> (history or None,
    a message for the user or ""). VDL always starts, even without it.
    """
    try:
        history = vdl_store.Store.open_in(folder)
    except vdl_store.StoreLocked:
        print("VDL: another VDL window is open - this one keeps no history")
        return None, "Your Library is open in another VDL window."
    except vdl_store.HistoryUnavailable as e:
        print("VDL: history unavailable:", repr(e.__cause__ or e))
        return None, (f"Your Library can't be opened right now: {e}. "
                      "Nothing was deleted - your downloads and their files are safe.")
    except Exception as e:                      # never stop VDL from starting
        print("VDL: history unavailable:", repr(e))
        return None, ("Your Library can't be opened right now. "
                      "Nothing was deleted - your downloads and their files are safe.")
    problem = ""
    try:
        if history.reset_reason:
            print("VDL:", history.reset_reason)
            problem = ("VDL's Library file was damaged, so a new one was started. "
                       "Your downloaded files are not affected.")
        history.recover()
        history.check_files()
    except Exception as e:
        print("VDL: history check failed:", e)
    return history, problem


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
        self.history, history_problem = open_history(self.user_data_dir)
        self.root_widget = Root(store, history=self.history, history_problem=history_problem)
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
        # (after the player screen Android can take a few seconds to hand the
        # surface back on slow phones: redraw a few more times)
        for delay in (0.1, 1.0, 2.5, 4.5):
            Clock.schedule_once(redraw, delay)
        if self.root_widget:
            self.root_widget.apply_player_results()
            try:
                self.root_widget.resume_update()
            except Exception as e:
                print("VDL: update after settings:", repr(e))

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


def usable_screen():
    """
    The screen area free of panels and docks (x, y, width, height) from SDL2,
    which Kivy ships - or None when it can't be asked (then defaults are used).
    """
    import ctypes
    import ctypes.util
    import glob
    import kivy
    here = os.path.dirname(kivy.__file__)
    names = (glob.glob(os.path.join(here, "..", "Kivy.libs", "libSDL2-*.so*"))       # Linux wheels
             + glob.glob(os.path.join(here, ".dylibs", "SDL2*"))                       # macOS wheels
             + glob.glob(os.path.join(sys.prefix, "share", "sdl2", "bin", "SDL2.dll"))  # Windows (kivy_deps)
             + [ctypes.util.find_library("SDL2") or ""])

    class Rect(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("w", ctypes.c_int), ("h", ctypes.c_int)]
    for name in names:
        if not name or any(k in os.path.basename(name).lower() for k in ("image", "mixer", "ttf")):
            continue
        try:
            rect = Rect()
            if ctypes.CDLL(name).SDL_GetDisplayUsableBounds(0, ctypes.byref(rect)) == 0 and rect.h > 0:
                return rect.x, rect.y, rect.w, rect.h
        except (OSError, AttributeError):
            continue
    return None


def fit_desktop_window(width=1180, height=800, min_width=380, min_height=560):
    """Open the window fully on screen (never taller than the free area), centred,
    resizable down to a size where the layout still works."""
    w, h = dp(width), dp(height)
    Window.minimum_width, Window.minimum_height = dp(min_width), dp(min_height)
    try:
        area = usable_screen()
    except Exception:
        area = None
    if area:
        x, y, aw, ah = area
        frame = dp(48)                             # the window's own title bar + a margin
        h = max(dp(min_height), min(h, ah - frame))
        w = min(w, aw - dp(24))
        Window.size = (w, h)
        Window.left = int(x + (aw - w) / 2)
        Window.top = int(y + max(dp(8), (ah - h - frame) / 2 + frame - dp(8)))
    else:
        Window.size = (w, min(h, dp(700)))


if __name__ == "__main__":
    if not core.IS_ANDROID:
        fit_desktop_window()
    VDLApp().run()
