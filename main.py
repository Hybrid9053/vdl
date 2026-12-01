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
from kivy.uix.button import Button  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402
from kivy.utils import get_color_from_hex as hexc  # noqa: E402

# On Android, yt-dlp ships as one zip (smaller install than ~1000 loose files).
_YTDLP_ZIP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "yt_dlp.zip")
if (hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ) and os.path.exists(_YTDLP_ZIP):
    sys.path.insert(0, _YTDLP_ZIP)

import vdl_core as core  # noqa: E402
import vdl_net  # noqa: E402
import vdl_store  # noqa: E402

COLORS = {
    core.QUEUED: "#6B7280", core.WORKING: "#7C5CFF", core.MERGING: "#F59E0B",
    core.DONE: "#22C55E", core.FAILED: "#EF4444", core.SKIPPED: "#9CA3AF",
    core.CANCELLED: "#9CA3AF", core.MISSING: "#9CA3AF", core.PAUSED: "#C0C4CC",
    core.RETRY_WAIT: "#F59E0B", core.WAITING_NETWORK: "#F59E0B",
}
WAITING = (core.RETRY_WAIT, core.WAITING_NETWORK)
SERVICE_WAIT_LIMIT = 30 * 60   # keep the background service this long for waiting downloads
HISTORY_ON_SCREEN = 100      # most recent downloads shown again when VDL opens
QUALITY_LABELS = {v[0]: k for k, v in core.QUALITIES.items()}
PARALLEL_LABELS = {f"{n} at a time": n for n in (1, 2, 3, 4, 5)}

KV = """
#:import hexc kivy.utils.get_color_from_hex

<FlatButton>:
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    color: hexc('#F3F4F6')
    font_size: '15sp'
    bold: True
    canvas.before:
        Color:
            rgba: self.bg if self.state == 'normal' else [c * 0.75 for c in self.bg[:3]] + [1]
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]

<Option@SpinnerOption>:
    background_normal: ''
    background_color: hexc('#262A33')
    color: hexc('#F3F4F6')
    height: dp(46)
    font_size: '15sp'

<FlatSpinner@Spinner>:
    option_cls: 'Option'
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    color: hexc('#F3F4F6')
    font_size: '14sp'
    canvas.before:
        Color:
            rgba: hexc('#262A33')
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]

<JobCard>:
    orientation: 'horizontal'
    size_hint_y: None
    height: dp(84)
    padding: dp(12), dp(8), dp(8), dp(8)
    spacing: dp(8)
    canvas.before:
        Color:
            rgba: hexc('#1A1D24')
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(4)
        Label:
            text: root.title
            bold: True
            font_size: '14sp'
            color: hexc('#F3F4F6')
            text_size: self.width, None
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            size_hint_y: None
            height: dp(22)
        Widget:
            size_hint_y: None
            height: dp(6)
            canvas:
                Color:
                    rgba: hexc('#2D313B')
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(3)]
                Color:
                    rgba: root.color
                RoundedRectangle:
                    pos: self.pos
                    size: self.width * root.progress, self.height
                    radius: [dp(3)]
        Label:
            text: root.status
            font_size: '12sp'
            color: root.color if root.color[0] > 0.8 else hexc('#9CA3AF')
            text_size: self.width, None
            shorten: True
            halign: 'left'
            size_hint_y: None
            height: dp(20)
    # Per-download buttons: Pause+Cancel (downloading), Resume+Cancel (paused),
    # Retry+Remove (failed/cancelled), Remove (finished)
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(4)
        size_hint: None, None
        width: dp(78)
        height: dp(68) if root.action2 else dp(36)
        pos_hint: {'center_y': 0.5}
        FlatButton:
            text: root.action
            bg: root.action_bg
            font_size: '12sp'
            opacity: 1 if root.action else 0
            disabled: not root.action
            on_release: root.do_action()
        FlatButton:
            text: root.action2
            bg: root.action2_bg
            font_size: '12sp'
            size_hint_y: 1 if root.action2 else None
            height: 0
            opacity: 1 if root.action2 else 0
            disabled: not root.action2
            on_release: root.do_action(2)

<AboutView>:
    size_hint: 0.92, None
    height: dp(560)
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: 0, 0, 0, 0.75
    BoxLayout:
        orientation: 'vertical'
        padding: dp(20)
        spacing: dp(10)
        canvas.before:
            Color:
                rgba: hexc('#1A1D24')
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(18)]
        Image:
            source: 'assets/icon.png'
            size_hint_y: None
            height: dp(76)
        Label:
            text: 'VDL - Fast Video Downloader'
            bold: True
            font_size: '18sp'
            color: hexc('#F3F4F6')
            size_hint_y: None
            height: dp(26)
        Label:
            text: 'Version ' + root.version
            font_size: '13sp'
            color: hexc('#9CA3AF')
            size_hint_y: None
            height: dp(18)
        Widget:
            size_hint_y: None
            height: dp(4)
        Label:
            text: 'Made by'
            font_size: '13sp'
            color: hexc('#9CA3AF')
            size_hint_y: None
            height: dp(18)
        Label:
            text: root.author
            bold: True
            font_size: '20sp'
            color: hexc('#A78BFA')
            size_hint_y: None
            height: dp(30)
        Label:
            text: 'Follow me for updates and new projects'
            font_size: '13sp'
            color: hexc('#D1D5DB')
            size_hint_y: None
            height: dp(20)
        FlatButton:
            text: 'GitHub  -  @Hybrid9053'
            bg: hexc('#2D333B')
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.github)
        FlatButton:
            text: 'LinkedIn  -  Ibrahim Abdalla Sharif'
            bg: hexc('#0A66C2')
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.linkedin)
        FlatButton:
            text: 'Source code & new versions'
            bg: hexc('#3B2F75')
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.repo)
        Label:
            text: 'Free & open source (MIT) - powered by yt-dlp, aria2 and Kivy.\\nOnly download videos you have the right to save.'
            font_size: '11sp'
            color: hexc('#6B7280')
            halign: 'center'
            text_size: self.width, None
            size_hint_y: None
            height: dp(34)
        FlatButton:
            text: 'Close'
            size_hint_y: None
            height: dp(44)
            on_release: root.dismiss()

<Root>:
    orientation: 'vertical'
    padding: dp(14), dp(14), dp(14), dp(10)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc('#0F1115')
        Rectangle:
            pos: self.pos
            size: self.size

    BoxLayout:
        size_hint_y: None
        height: dp(44)
        spacing: dp(8)
        Label:
            text: 'VDL'
            font_size: '26sp'
            bold: True
            color: hexc('#7C5CFF')
            size_hint_x: None
            width: self.texture_size[0]
        Label:
            text: 'Fast Video Downloader'
            font_size: '15sp'
            color: hexc('#9CA3AF')
            text_size: self.size
            halign: 'left'
            valign: 'middle'
        FlatButton:
            text: 'About'
            font_size: '13sp'
            size_hint_x: None
            width: dp(72)
            on_release: root.show_about()

    FlatButton:
        text: root.update_text
        bg: hexc('#16A34A')
        font_size: '14sp'
        size_hint_y: None
        height: dp(46) if root.update_text else 0
        opacity: 1 if root.update_text else 0
        disabled: not root.update_text
        on_release: root.open_update()

    # Link input: paste one link (or several) and tap ADD - it starts right away,
    # even while other downloads are running.
    BoxLayout:
        size_hint_y: None
        height: dp(50)
        spacing: dp(8)
        TextInput:
            id: link_input
            hint_text: 'Paste a link (video, magnet or .torrent)'
            multiline: False
            write_tab: False
            font_size: '14sp'
            padding: dp(10), dp(15)
            background_normal: ''
            background_active: ''
            background_color: hexc('#1A1D24')
            foreground_color: hexc('#F3F4F6')
            hint_text_color: hexc('#6B7280')
            cursor_color: hexc('#7C5CFF')
            on_text_validate: root.add_from_input()
        FlatButton:
            text: 'ADD'
            bg: hexc('#7C5CFF')
            font_size: '17sp'
            size_hint_x: None
            width: dp(84)
            on_release: root.add_from_input()

    BoxLayout:
        size_hint_y: None
        height: dp(44)
        spacing: dp(8)
        FlatButton:
            text: 'Paste'
            on_release: root.paste()
        FlatButton:
            text: 'Clear finished'
            font_size: '13sp'
            on_release: root.clear_finished()
        FlatButton:
            text: 'Turbo: ON' if root.turbo else 'Turbo: OFF'
            bg: hexc('#9A3412') if root.turbo else hexc('#262A33')
            font_size: '13sp'
            on_release: root.turbo = not root.turbo; root.save_settings()

    BoxLayout:
        size_hint_y: None
        height: dp(44)
        spacing: dp(8)
        FlatSpinner:
            id: quality
            text: root.quality_label
            values: root.quality_values
            on_text: root.save_settings()
        FlatSpinner:
            id: parallel
            text: root.parallel_label
            values: root.parallel_values
            on_text: root.save_settings()
        FlatButton:
            id: playlist
            text: 'Playlists: ON' if root.playlist else 'Playlists: OFF'
            bg: hexc('#3B2F75') if root.playlist else hexc('#262A33')
            font_size: '13sp'
            on_release: root.playlist = not root.playlist; root.save_settings()

    BoxLayout:
        size_hint_y: None
        height: dp(34)
        spacing: dp(8)
        Label:
            text: root.summary
            markup: True
            color: hexc('#D1D5DB')
            font_size: '13sp'
            text_size: self.size
            halign: 'left'
            valign: 'middle'
            shorten: True
        FlatButton:
            text: 'Cancel all'
            bg: hexc('#7F1D1D')
            font_size: '12sp'
            size_hint_x: None
            width: dp(92) if root.running else 0
            opacity: 1 if root.running else 0
            disabled: not root.running
            on_release: root.cancel_all()

    ScrollView:
        do_scroll_x: False
        bar_width: dp(4)
        GridLayout:
            id: job_list
            cols: 1
            spacing: dp(8)
            size_hint_y: None
            height: self.minimum_height

    Label:
        text: 'Made by ' + root.author + '  -  tap About to follow'
        font_size: '11sp'
        color: hexc('#7C5CFF')
        size_hint_y: None
        height: dp(16)

    BoxLayout:
        size_hint_y: None
        height: dp(36)
        spacing: dp(8)
        Label:
            text: 'Saving to: ' + root.folder
            font_size: '11sp'
            color: hexc('#6B7280')
            text_size: self.size
            halign: 'left'
            valign: 'middle'
            shorten: True
            shorten_from: 'left'
        FlatButton:
            text: 'Open folder'
            font_size: '12sp'
            size_hint_x: None
            width: dp(100) if root.can_open_folder else 0
            opacity: 1 if root.can_open_folder else 0
            disabled: not root.can_open_folder
            on_release: root.open_folder()
"""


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


class FlatButton(Button):
    bg = ListProperty(hexc("#262A33"))


class JobCard(BoxLayout):
    title = StringProperty("")
    status = StringProperty("")
    progress = NumericProperty(0)
    color = ListProperty(hexc("#6B7280"))
    action = StringProperty("")                  # "Pause" / "Resume" / "Retry" / "Remove"
    action_bg = ListProperty(hexc("#262A33"))
    action2 = StringProperty("")                 # "Cancel" / "Remove" (or none)
    action2_bg = ListProperty(hexc("#262A33"))

    def __init__(self, root, job, manager, number, **kw):
        super().__init__(**kw)
        self.root_widget, self.job, self.manager, self.number = root, job, manager, number

    def do_action(self, which=1):     # (not "on_action": Kivy reserves on_<property> names)
        self.root_widget.card_action(self, self.action if which == 1 else self.action2)

    def on_touch_up(self, touch):
        if super().on_touch_up(touch):            # the card's own button handled it
            return True
        if self.collide_point(*touch.pos) and abs(touch.y - touch.oy) < dp(12):
            self.root_widget.show_job_details(self.job)   # a tap (not a scroll)
            return True
        return False


ACTIVE = (core.QUEUED, core.WORKING, core.MERGING)


class RestoredBatch:
    """Finished downloads loaded from history; looks like an ended DownloadManager to the UI."""
    _finished = True
    cancelled = False

    def __init__(self, jobs):
        self.all_jobs = jobs

    def cancel_job(self, job):
        pass

    def cancel(self):
        pass


class Root(BoxLayout):
    author = StringProperty(core.AUTHOR)
    update_text = StringProperty("")
    summary = StringProperty("")
    folder = StringProperty("")
    running = BooleanProperty(False)
    playlist = BooleanProperty(False)
    turbo = BooleanProperty(True)
    wifi_only = BooleanProperty(False)
    can_open_folder = BooleanProperty(not core.IS_ANDROID)
    quality_values = ListProperty(list(QUALITY_LABELS))
    parallel_values = ListProperty(list(PARALLEL_LABELS))
    quality_label = StringProperty("Best available")
    parallel_label = StringProperty("3 at a time")

    IDLE_TEXT = "Paste a link and tap ADD - add more any time"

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
        super().__init__(**kw)
        self.manager = None            # the batch new links are added to
        self.managers = []             # every batch that still has cards on screen
        self.cards = {}                # id(job) -> JobCard
        self._card_count = 0
        self._cancel_time = None
        self.service = ServiceKeeper(self)
        self.folder = self.default_folder()
        self.summary = self.IDLE_TEXT
        self._submit_lock = threading.RLock()
        self.scheduler = None
        self._restore_history()
        if self.history is not None:
            # starts downloads again after a temporary error / when the connection is back
            self.scheduler = core.Scheduler(self.history, self._submit,
                                            wifi_only=lambda: self.wifi_only).start()
            self.service.ensure_running()
        self._loading = False
        self._update = None
        Clock.schedule_interval(self._refresh, 0.4)
        threading.Thread(target=self._check_update, daemon=True).start()

    # ----- history
    def _restore_history(self):
        """Show recent downloads from earlier sessions (oldest first, like new ones)."""
        if self.history is None:
            return
        try:
            shown = [s for s in vdl_store.STATES if s not in vdl_store.ACTIVE_STATES] + [
                vdl_store.PAUSED, vdl_store.RETRY_WAIT, vdl_store.WAITING_NETWORK]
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
            self.summary = (f"[color=#F59E0B]{gave_up} download{'s were' if gave_up != 1 else ' was'}"
                            " interrupted several times - tap Retry[/color]")
        resume = [item for item in resume if item]
        if resume:
            # downloads interrupted by closing VDL continue by themselves
            Clock.schedule_once(lambda dt: self._continue(resume), 0)

    def _continue(self, items):
        self._submit(items)
        n = len(items)
        self.summary = f"Continuing {n} download{'s' if n != 1 else ''} from last time"

    def _forget(self, job):
        """Remove a finished download from history (Remove / Clear finished / Retry)."""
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

    def save_settings(self):
        if self._loading or not hasattr(self, "ids") or "quality" not in self.ids:
            return
        self.store.put("settings", quality=self.ids.quality.text, parallel=self.ids.parallel.text,
                       playlist=self.playlist, turbo_v2=self.turbo, wifi_only=self.wifi_only)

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
        box.text = (box.text + " " + (Clipboard.paste() or "")).strip()
        box.focus = True

    def add_from_input(self):
        box = self.ids.link_input
        if self.add_links(box.text):
            box.text = ""

    def add_links(self, text):
        """Start the links in `text` right away (joining running downloads)."""
        urls = core.extract_urls(text if isinstance(text, str) else " ".join(text))
        if not urls:
            self.summary = "[color=#F59E0B]That doesn't look like a link (http://, https:// or magnet:)[/color]"
            return False
        new = [u for u in urls if not core.is_downloading(u)]
        if not new:
            self.summary = "[color=#F59E0B]Already downloading - see the list below[/color]"
            return True
        self._submit(new)
        n, skipped = len(new), len(urls) - len(new)
        self.summary = f"Added {n} link{'s' if n != 1 else ''}" + (
            f" ({skipped} already downloading)" if skipped else "")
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
        quality = QUALITY_LABELS.get(self.ids.quality.text, "best")
        jobs = PARALLEL_LABELS.get(self.ids.parallel.text, 3)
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
        if job.status in (core.DONE, core.FAILED) and not getattr(job, "_notified", False):
            job._notified = True
            notify_finished(job)

    # ----- per-download buttons
    def card_action(self, card, action):
        job = card.job
        if action == "Pause" and job.status in ACTIVE:
            card.manager.pause_job(job)
            card.status, card.action, card.action2 = "Pausing...", "", ""
        elif action == "Cancel" and job.status in ACTIVE:
            card.manager.cancel_job(job)
            card.status, card.action, card.action2 = "Cancelling...", "", ""
        elif action == "Cancel" and job.status in (core.PAUSED,) + WAITING:
            self._set_history_state(job, vdl_store.CANCELLED)
            job.status = core.CANCELLED
        elif action in ("Resume", "Retry", "Try now") and job.status in (
                core.PAUSED, core.FAILED, core.CANCELLED) + WAITING:
            self.resume(job)
        elif action == "Remove":
            self._remove_card(card)

    def resume(self, job):
        """Resume / Retry: the same history item continues (old card is replaced)."""
        item = None
        if self.history is not None and job.item_id is not None:
            try:
                item = self.history.get(job.item_id)
            except Exception as e:
                print("VDL: could not read history:", e)
        if core.is_downloading(job.url):
            self.summary = "[color=#F59E0B]Already downloading - see the list below[/color]"
            return
        self._submit([item] if item else [job.url])
        self.summary = "Resuming..." if job.status == core.PAUSED else "Trying again..."

    def _set_history_state(self, job, state):
        if self.history is None or job.item_id is None:
            return
        try:
            self.history.transition(job.item_id, state, detail="by user")
        except Exception as e:
            print("VDL: could not update history:", e)

    def _remove_card(self, card, forget=True):
        if forget:
            self._forget(card.job)
        self.ids.job_list.remove_widget(card)
        self.cards.pop(id(card.job), None)
        card.job.hidden = True

    def show_job_details(self, job):
        """Full details of one download - including the complete error message."""
        from kivy.uix.label import Label
        from kivy.uix.popup import Popup
        from kivy.uix.scrollview import ScrollView
        from kivy.utils import escape_markup as esc      # titles/errors may contain [ ] &
        lines = [f"[b]{esc(job.title)}[/b]", "", f"Status: {esc(job.status_text())}", f"Link: {esc(job.url)}"]
        if job.error:
            lines += ["", "[b]Error[/b]", esc(job.error)]
        if job.filepath:
            lines += ["", f"Saved to: {esc(job.filepath)}"]
        if job.resumable is not None and job.status not in (core.DONE, core.SKIPPED, core.MISSING):
            lines += ["", "If paused or interrupted: " + (
                "continues where it stopped" if job.resumable else "starts again from the beginning")]
        label = Label(text="\n".join(lines), markup=True, font_size="13sp", halign="left",
                      valign="top", size_hint_y=None, color=hexc("#E5E7EB"))
        label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                   texture_size=lambda w, v: setattr(w, "height", v[1]))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(label)
        Popup(title="Download details", content=scroll, size_hint=(0.92, 0.6),
              separator_color=hexc("#7C5CFF"), background_color=hexc("#1A1D24")).open()

    def clear_finished(self):
        for card in list(self.cards.values()):
            if card.job.status not in ACTIVE:
                self._remove_card(card)
        if not self.cards:
            self.summary = self.IDLE_TEXT

    def cancel_all(self):
        for manager in self.managers:
            manager.cancel()
        self._cancel_time = time.time()
        self.summary = "Cancelling..."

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

    def _refresh(self, dt):
        # The clock stops while VDL is in the background: a long gap between
        # ticks means we just came back, so repaint the screen.
        now = time.time()
        if now - getattr(self, "_last_tick", now) > 1.5:
            self.force_redraw()
        self._last_tick = now
        jobs = []
        for manager in self.managers:
            for job in list(manager.all_jobs):
                if getattr(job, "hidden", False):
                    continue
                jobs.append(job)
                card = self.cards.get(id(job))
                if card is None:
                    if job.item_id is not None:          # resumed: replaces its old card
                        for old in [c for c in self.cards.values()
                                    if c.job is not job and c.job.item_id == job.item_id]:
                            self._remove_card(old, forget=False)
                    self._card_count += 1
                    card = self.cards[id(job)] = JobCard(self, job, manager, self._card_count)
                    self.ids.job_list.add_widget(card)
                self._update_card(card, job, manager)
        # Forget batches that are over and have no cards left on screen
        self.managers = [m for m in self.managers if not self._batch_over(m)
                         or any(id(j) in self.cards for j in m.all_jobs)]
        if self.manager is not None and self._batch_over(self.manager):
            self.manager = None

        running = any(not self._batch_over(m) for m in self.managers)
        done = sum(j.status == core.DONE for j in jobs)
        failed = sum(j.status == core.FAILED for j in jobs)
        active = sum(j.status in (core.WORKING, core.MERGING) for j in jobs)
        waiting = sum(j.status == core.QUEUED for j in jobs)
        paused = sum(j.status == core.PAUSED for j in jobs)
        waiting_n = sum(j.status in WAITING for j in jobs)
        speed = sum((j.speed or 0) for j in jobs if j.status == core.WORKING)

        if running != self.running:
            self.running = running             # (the notification is handled by ServiceKeeper)
        if running:
            parts = [f"{active} downloading"]
            if waiting:
                parts.append(f"{waiting} waiting")
            parts.append(f"[b]{core.human_size(speed)}/s[/b]")
            if paused:
                parts.append(f"{paused} paused")
            if waiting_n:
                parts.append(f"{waiting_n} will retry")
            parts.append(f"{done}/{len(jobs)} done")
            self.summary = "  -  ".join(parts)
        elif waiting_n and not self.summary.startswith("[color=#F59E0B]"):
            self.summary = (f"[color=#F59E0B]{waiting_n} waiting[/color] - VDL continues "
                            f"{'them' if waiting_n != 1 else 'it'} automatically  -  {done}/{len(jobs)} done")
        elif jobs and not self.summary.startswith(("Added", "[color=#F59E0B]")):
            self.summary = (f"[b]Finished:[/b] [color=#22C55E]{done} downloaded[/color]"
                            + (f"  [color=#EF4444]{failed} failed[/color]" if failed else "")
                            + (f"  [color=#C0C4CC]{paused} paused[/color]" if paused else "")
                            + (f"  [color=#F59E0B]{waiting_n} will retry[/color]" if waiting_n else ""))
        elif not jobs and not self.summary.startswith("[color=#F59E0B]"):
            self.summary = self.IDLE_TEXT

    def _update_card(self, card, job, manager):
        card.title = f"{card.number}. {job.title}"
        card.status = job.status_text()
        card.color = hexc(COLORS.get(job.status, "#6B7280"))
        over = self._batch_over(manager)
        purple, red, grey = hexc("#3B2F75"), hexc("#7F1D1D"), hexc("#262A33")
        if job.status in ACTIVE and (job.stop_requested or manager.cancelled):
            pausing = job.pause_requested and not manager.cancelled
            card.status = ("Paused" if pausing else "Cancelled") if over else (
                "Pausing..." if pausing else "Cancelling...")
            card.color = hexc(COLORS[core.CANCELLED])
            card.action = card.action2 = ""
        elif job.status == core.MERGING:              # almost done: pausing would only lose time
            card.action, card.action_bg, card.action2 = "Cancel", red, ""
        elif job.status in ACTIVE:
            card.action, card.action_bg = "Pause", grey
            card.action2, card.action2_bg = "Cancel", red
        elif job.status == core.PAUSED:
            card.action, card.action_bg = "Resume", purple
            card.action2, card.action2_bg = "Cancel", grey
        elif job.status in WAITING:
            card.action, card.action_bg = "Try now", purple
            card.action2, card.action2_bg = "Cancel", grey
        elif job.status in (core.FAILED, core.CANCELLED):
            card.action, card.action_bg = "Retry", purple
            card.action2, card.action2_bg = "Remove", grey
        else:
            card.action, card.action_bg, card.action2 = "Remove", grey, ""
        if job.status == core.PAUSED and job.total:
            card.progress = job.downloaded / job.total
        if job.status in (core.DONE, core.SKIPPED):
            card.progress = 1
        elif job.status == core.WORKING:
            card.progress = job.percent / 100.0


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
        Window.clearcolor = hexc("#0F1115")
        Window.softinput_mode = "below_target"
        Builder.load_string(KV)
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
        activity.bind(on_new_intent=self._on_new_intent)
        android_preload_classes()             # before any background thread needs them
        # Start the download engine for torrents / 16-connection files now, while idle
        core.prestart_aria2(self.root_widget.default_folder(),
                            os.path.join(self.user_data_dir, "aria2"))
        android_ask_notification_permission()
        start_intent = autoclass("org.kivy.android.PythonActivity").mActivity.getIntent()
        FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY = 0x00100000
        if start_intent is not None and not (start_intent.getFlags() & FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY):
            Clock.schedule_once(lambda dt: self._on_new_intent(start_intent), 0.5)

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
        text, _start_now = android_intent_links(intent)
        if text:
            self.root_widget.add_links(text)


if __name__ == "__main__":
    if not core.IS_ANDROID:
        Window.size = (dp(420), dp(820))
    VDLApp().run()
