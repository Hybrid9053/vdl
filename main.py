"""
main.py - VDL graphical app (Kivy). Runs on Android (built with buildozer)
and on desktop (Linux / Windows / macOS):  python3 main.py
"""

import os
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

COLORS = {
    core.QUEUED: "#6B7280", core.WORKING: "#7C5CFF", core.MERGING: "#F59E0B",
    core.DONE: "#22C55E", core.FAILED: "#EF4444", core.SKIPPED: "#9CA3AF",
    core.CANCELLED: "#9CA3AF",
}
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
    orientation: 'vertical'
    size_hint_y: None
    height: dp(78)
    padding: dp(12), dp(8)
    spacing: dp(4)
    canvas.before:
        Color:
            rgba: hexc('#1A1D24')
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]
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

    TextInput:
        id: links
        hint_text: 'Paste video links here - one per line, as many as you want.\\n(YouTube, TikTok, Instagram, Facebook, X, Vimeo, 1000+ sites, and magnet / torrent links)'
        size_hint_y: None
        height: dp(130)
        font_size: '14sp'
        padding: dp(10), dp(10)
        background_normal: ''
        background_active: ''
        background_color: hexc('#1A1D24')
        foreground_color: hexc('#F3F4F6')
        hint_text_color: hexc('#6B7280')
        cursor_color: hexc('#7C5CFF')
        on_text: root.update_count()

    BoxLayout:
        size_hint_y: None
        height: dp(44)
        spacing: dp(8)
        FlatButton:
            text: 'Paste'
            on_release: root.paste()
        FlatButton:
            text: 'Clear'
            on_release: root.clear_links()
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
        id: action_row
        size_hint_y: None
        height: dp(54)
        spacing: dp(8)
        FlatButton:
            # Shown only while downloading (added/removed in Root.on_running):
            # starts links pasted / shared / tapped since the batch began
            id: add_btn
            text: ('ADD NEW LINKS (%d)' % root.new_links) if root.new_links else 'ADD NEW LINKS'
            bg: hexc('#7C5CFF') if root.new_links else hexc('#3A3F4B')
            font_size: '15sp'
            size_hint_x: 0.62
            disabled: not root.new_links
            on_release: root.add_new_links()
        FlatButton:
            text: 'CANCEL' if root.running else 'DOWNLOAD ALL'
            bg: hexc('#DC2626') if root.running else hexc('#7C5CFF')
            font_size: '15sp' if root.running else '18sp'
            size_hint_x: 0.38
            on_release: root.toggle_download()

    Label:
        text: root.summary
        markup: True
        color: hexc('#D1D5DB')
        font_size: '13sp'
        size_hint_y: None
        height: dp(22)
        text_size: self.size
        halign: 'left'
        valign: 'middle'
        shorten: True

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


def android_background_service(text=None):
    """
    Keep downloading when VDL is in the background: start (or update) the
    foreground service with a progress notification; text=None stops it.
    """
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        service = autoclass("org.vdlapp.vdl.VdlDownloadService")
        if text is None:
            service.stop(activity)
        else:
            service.update(activity, text)
    except Exception as e:
        print("VDL: background service unavailable:", e)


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
        data = fh.read(20 * 1024 * 1024)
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


class Root(BoxLayout):
    author = StringProperty(core.AUTHOR)
    update_text = StringProperty("")
    count_text = StringProperty("No links yet")
    summary = StringProperty("")
    folder = StringProperty("")
    running = BooleanProperty(False)
    playlist = BooleanProperty(False)
    turbo = BooleanProperty(True)
    new_links = NumericProperty(0)          # links in the box not yet sent to the running batch
    can_open_folder = BooleanProperty(not core.IS_ANDROID)
    quality_values = ListProperty(list(QUALITY_LABELS))
    parallel_values = ListProperty(list(PARALLEL_LABELS))
    quality_label = StringProperty("Best available")
    parallel_label = StringProperty("3 at a time")

    def __init__(self, store, **kw):
        self.store = store
        self._loading = True
        if store.exists("settings"):
            s = store.get("settings")
            self.quality_label = s.get("quality", self.quality_label)
            self.parallel_label = s.get("parallel", self.parallel_label)
            self.playlist = s.get("playlist", False)
            # v2.2.0 turns Turbo on by default (stored under a new key)
            self.turbo = s.get("turbo_v2", True)
        super().__init__(**kw)
        self._add_btn = self.ids.add_btn
        self.on_running(self, self.running)
        self.manager = None
        self._service_text, self._service_time = "", 0
        self._submitted = set()
        self._pending_links = None
        self.cards = {}
        self._finished = False
        self._refresh_event = None
        self.folder = self.default_folder()
        self.summary = "Ready - paste links, then tap DOWNLOAD ALL"
        self._loading = False
        self._update = None
        threading.Thread(target=self._check_update, daemon=True).start()

    # ----- settings / folders
    def default_folder(self):
        if core.IS_ANDROID:
            return android_output_dir()
        return os.path.expanduser(os.path.join("~", "Downloads", "Videos"))

    def save_settings(self):
        if self._loading or not hasattr(self, "ids") or "quality" not in self.ids:
            return
        self.store.put("settings", quality=self.ids.quality.text,
                       parallel=self.ids.parallel.text, playlist=self.playlist, turbo_v2=self.turbo)

    def open_folder(self):
        os.makedirs(self.folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(self.folder)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", self.folder])
        else:
            subprocess.Popen(["xdg-open", self.folder])

    # ----- updates
    def _check_update(self):             # background thread
        info = core.check_for_update(abi=android_abi() if core.IS_ANDROID else None)
        if info:
            self._show_update(info)

    @mainthread
    def _show_update(self, info):
        self._update = info
        self.update_text = f"Update available: v{info['version']}  -  tap to download"

    def open_update(self):
        if self._update:
            open_url(self._update.get("apk_url") or self._update["page_url"])

    def show_about(self):
        AboutView().open()

    # ----- links box
    def urls(self):
        return core.extract_urls(self.ids.links.text)

    def update_count(self):
        if self.running:
            self.new_links = len([u for u in self.urls() if u not in self._submitted])
        n = len(self.urls())
        self.count_text = "No links yet" if not n else f"{n} link{'s' if n != 1 else ''} ready"
        if not self.running:
            self.summary = (f"{self.count_text} - tap DOWNLOAD ALL" if n
                            else "Ready - paste links, then tap DOWNLOAD ALL")

    def add_text(self, text):
        box = self.ids.links
        if box.text and not box.text.endswith("\n"):
            box.text += "\n"
        box.text += text.strip() + "\n"

    def paste(self):
        self.add_text(Clipboard.paste() or "")

    def clear_links(self):
        if not self.running:
            self.ids.links.text = ""
            self.ids.job_list.clear_widgets()
            self.cards.clear()
            self.summary = ""

    # ----- downloading
    def toggle_download(self, only=None):
        """Start (or cancel) downloads. `only`: download just these links."""
        if self.running:
            if self.manager:
                self.manager.cancel()
            self._cancel_time = time.time()
            self.summary = "Cancelling..."
            return
        self._cancel_time = None
        urls = core.extract_urls(" ".join(only)) if only else self.urls()
        self._submitted = set(urls)
        self.new_links = 0
        if not urls:
            self.summary = "[color=#F59E0B]Paste at least one video link first.[/color]"
            return
        self.ids.job_list.clear_widgets()
        self.cards.clear()
        self.folder = self.default_folder()
        quality = QUALITY_LABELS.get(self.ids.quality.text, "best")
        jobs = PARALLEL_LABELS.get(self.ids.parallel.text, 3)
        fix_std_streams()
        self.manager = core.DownloadManager(
            self.folder, quality=quality, jobs=jobs, playlist=self.playlist, turbo=self.turbo,
            state_dir=os.path.join(App.get_running_app().user_data_dir, "aria2"),
            on_finish=self._on_finish, on_log=lambda m: None)
        self._finished = False
        self.running = True
        if core.IS_ANDROID:
            android_keep_screen_on(True)
            android_background_service(f"Downloading {len(urls)} link{'s' if len(urls) != 1 else ''}...")
            self._service_text, self._service_time = "", 0
        self.manager.start(urls)
        self._refresh_event = Clock.schedule_interval(self._refresh, 0.4)

    def on_running(self, _widget, running):
        """Show 'ADD NEW LINKS' next to 'CANCEL' only while downloading."""
        row, add = self.ids.action_row, self._add_btn
        if running and add.parent is None:
            row.add_widget(add, index=len(row.children))     # leftmost
        elif not running and add.parent is not None:
            row.remove_widget(add)

    def add_new_links(self, only=None):
        """Send links added since the batch started to the running downloads."""
        links = core.extract_urls(" ".join(only)) if only else self.urls()
        new = [u for u in links if u not in self._submitted]
        if not new:
            return
        if self.running and self.manager and self.manager.add(new):
            self._submitted.update(new)
            self.new_links = 0
            self.summary = f"Added {len(new)} link{'s' if len(new) != 1 else ''} to the downloads"
        elif not self.running:
            self.toggle_download(only=new)
        else:                    # the batch was just finishing: start the new links next
            self._pending_links = new
            self.summary = "Starting the new links as soon as the current downloads finish..."

    def _on_finish(self, jobs):          # worker thread
        self._finished = True

    def _refresh(self, dt):
        if not self.manager:
            return
        jobs = list(self.manager.all_jobs)
        for job in jobs:
            card = self.cards.get(job.idx)
            if card is None:
                card = self.cards[job.idx] = JobCard()
                self.ids.job_list.add_widget(card)
            card.title = f"{job.idx}. {job.title}"
            card.status = job.status_text()
            card.color = hexc(COLORS.get(job.status, "#6B7280"))
            if self.manager.cancelled and job.status in (core.QUEUED, core.WORKING):
                card.status = "Cancelled" if self._finished else "Cancelling..."
                card.color = hexc(COLORS[core.CANCELLED])
            if job.status in (core.DONE, core.SKIPPED):
                card.progress = 1
            elif job.status == core.WORKING:
                card.progress = job.percent / 100.0
        done = sum(j.status == core.DONE for j in jobs)
        failed = sum(j.status == core.FAILED for j in jobs)
        skipped = sum(j.status == core.SKIPPED for j in jobs)
        active = sum(j.status in (core.WORKING, core.MERGING) for j in jobs)
        speed = sum((j.speed or 0) for j in jobs if j.status == core.WORKING)
        # A job stuck on a network request may not notice Cancel right away:
        # unlock the screen after a few seconds anyway (it won't start downloading).
        if (self.manager.cancelled and getattr(self, "_cancel_time", None)
                and time.time() - self._cancel_time > 8):
            self._finished = True
        if self._finished:
            self._refresh_event.cancel()
            self.running = False
            self.new_links = 0
            pending, self._pending_links = getattr(self, "_pending_links", None), None
            if pending:
                Clock.schedule_once(lambda dt: self.toggle_download(only=pending), 0.5)
            if core.IS_ANDROID:
                android_keep_screen_on(False)
                android_background_service(None)
            self.summary = (f"[b]Finished:[/b] [color=#22C55E]{done} downloaded[/color]  "
                            f"[color=#9CA3AF]{skipped} skipped[/color]  [color=#EF4444]{failed} failed[/color]")
        else:
            self.summary = (f"{done}/{len(jobs)} done  -  {active} downloading  -  "
                            f"[b]{core.human_size(speed)}/s[/b]")
            if core.IS_ANDROID:            # progress in the notification, every ~2 s
                text = f"{active} downloading  -  {core.human_size(speed)}/s  -  {done}/{len(jobs)} done"
                if text != self._service_text and time.time() - self._service_time > 2:
                    android_background_service(text)
                    self._service_text, self._service_time = text, time.time()


class VDLApp(App):
    title = "VDL - Fast Video Downloader"
    icon = "assets/icon.png"

    def build(self):
        fix_std_streams()
        Window.clearcolor = hexc("#0F1115")
        Window.softinput_mode = "below_target"
        Builder.load_string(KV)
        store = JsonStore(os.path.join(self.user_data_dir, "settings.json"))
        self.root_widget = Root(store)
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
        android_ask_notification_permission()
        start_intent = autoclass("org.kivy.android.PythonActivity").mActivity.getIntent()
        Clock.schedule_once(lambda dt: self._on_new_intent(start_intent), 0.5)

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
                Window.canvas.ask_update()
                if self.root_widget:
                    self.root_widget.canvas.ask_update()
                    for child in self.root_widget.walk():
                        child.canvas.ask_update()
            except Exception:
                pass
        for delay in (0, 0.3, 1.0, 2.5):
            Clock.schedule_once(redraw, delay)

    @mainthread
    def _refresh_folder(self):
        self.root_widget.folder = self.root_widget.default_folder()

    @mainthread
    def _on_new_intent(self, intent):
        text, start_now = android_intent_links(intent)
        if not text:
            return
        root = self.root_widget
        root.add_text(text)
        if start_now:
            if root.running:
                root.add_new_links(only=[text])      # joins the current downloads
            else:
                root.toggle_download(only=[text])


if __name__ == "__main__":
    if not core.IS_ANDROID:
        Window.size = (dp(420), dp(820))
    VDLApp().run()
