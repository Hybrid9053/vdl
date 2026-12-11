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

# Desktop: a magnet link clicked in the browser starts VDL with the link. When VDL
# is already open, hand the link to that window and quit before a second window
# appears (Kivy opens the window on import, below).
DESKTOP_LINKS = ""
if __name__ == "__main__" and not (hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ):
    import vdl_desktop
    DESKTOP_LINKS = vdl_desktop.links_from_args(sys.argv[1:])
    if DESKTOP_LINKS and vdl_desktop.send_to_running(DESKTOP_LINKS):
        sys.exit(0)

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
import vdl_plan  # noqa: E402
import vdl_player  # noqa: E402
import vdl_thumbs  # noqa: E402
import vdl_legacy  # noqa: E402
import vdl_update  # noqa: E402
import vdl_ui as ui  # noqa: E402
import vdl_live_ui  # noqa: E402,F401  (v3.1: registers LiveView for the KV below)
# Android glue (moved to vdl_android.py in v2.9.0; same names, same behaviour)
from vdl_android import (SERVICE_WAIT_LIMIT, ServiceKeeper, _JAVA, android_abi,  # noqa: E402,F401
                         android_ask_notification_permission, android_background_service,
                         android_copy_torrent, android_intent_links, android_keep_screen_on,
                         android_output_dir, android_preload_classes, android_public_dir,
                         android_system_bar_insets, notify_finished, open_url)
# Root's screen areas, moved out of main.py unchanged in v2.9.0 (WP4): mixins of Root
from vdl_dialogs import DialogsMixin  # noqa: E402
from vdl_ctl_update import UpdateMixin  # noqa: E402
from vdl_ctl_subtitles import SUB_LANG_CHOICES, SUB_MODE_KEYS, SUB_MODE_LABELS, SubtitlesMixin  # noqa: E402
from vdl_ctl_collect import QUALITY_LABELS, CollectMixin  # noqa: E402
from vdl_ctl_downloads import ACTIVE, FINISHED, WAITING, DownloadsMixin  # noqa: E402
from vdl_ctl_library import PLAYER_KEYS, PLAYER_LABELS, LibraryMixin  # noqa: E402
from vdl_ctl_storage import StorageMixin  # noqa: E402
from vdl_ctl_plan import PlanMixin  # noqa: E402
from vdl_i18n import tr  # noqa: E402

HISTORY_ON_SCREEN = 100      # most recent downloads shown again when VDL opens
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
        close = ui.FlatButton(text=tr("Close"), size_hint_y=None, height=dp(46))
        box.add_widget(close)
        popup = Popup(title=tr("Open-source licences"), content=box, size_hint=(0.94, 0.9),
                      title_color=hexc(ui.WHITE), separator_color=hexc(ui.SILVER),
                      background="", background_color=hexc(ui.SURFACE))
        close.bind(on_release=lambda b: popup.dismiss())
        popup.open()


# Activity order: what is moving first, then what waits, then what needs the user
ORDER = {core.WORKING: 0, core.MERGING: 0, core.QUEUED: 1, core.RETRY_WAIT: 2,
         core.WAITING_NETWORK: 2, core.PAUSED: 3, core.FAILED: 4, core.CANCELLED: 5}
TITLES = {"collect": tr("Collect"), "activity": tr("Activity"), "library": tr("Library"),
          "settings": tr("Settings"), "plan": tr("Plan"), "live": tr("Live TV")}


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


class Root(DialogsMixin, UpdateMixin, SubtitlesMixin, CollectMixin, DownloadsMixin,
           LibraryMixin, StorageMixin, PlanMixin, BoxLayout):
    author = StringProperty(core.AUTHOR)
    version = StringProperty(core.__version__)
    tab = StringProperty("collect")
    title_text = StringProperty(tr("Collect"))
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
    library_empty = StringProperty(tr("Finished downloads appear here."))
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
            return tr("History is off in this window (another VDL window is open).")
        return (tr("Tap Preview to see what a link is - title, length, qualities and size - "
                "before downloading it.\n\nDownloads continue in the background, "
                "even after VDL is closed."))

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
        if name == "plan":                         # (v3.0 Phase 2)
            self.refresh_plan()
        if name == "live":                         # (v3.1) Live TV keeps its own state
            self.ids.live_view.refresh()
        if name in ("library", "plan"):            # (v3.0 Phase 3) files changed meanwhile?
            self.recheck_files()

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
            if items and self.history.schema_version >= vdl_store.PLAN_SCHEMA:   # (v3.0 Phase 2)
                items = self._plan_activity_items(items)   # cleared from Activity, kept in the Plan
            resume = [self.history.get(i) for i in getattr(self.history, "recovered", ())]
        except Exception as e:
            print("VDL: could not read history:", e)
            return
        jobs = [core.Job.from_item(item, n) for n, item in enumerate(reversed(items), 1)]
        if jobs:
            self.managers.append(RestoredBatch(jobs))
        gave_up = len(getattr(self.history, "gave_up", ()))
        if gave_up:
            self.say(tr("{gave_up} download{were} interrupted several times - see Activity",
                        gave_up=gave_up, were='s were' if gave_up != 1 else ' was'), 8)
        resume = [item for item in resume if item]
        if resume:
            # downloads interrupted by closing VDL continue by themselves
            Clock.schedule_once(lambda dt: self._continue(resume), 0)

    def _continue(self, items):
        self._submit(items)
        n = len(items)
        self.say(tr("Continuing {n} download{s} from last time", n=n, s='s' if n != 1 else ''), 6)
        self.show_tab("activity")

    def _forget(self, job):
        """Remove a download from history (Remove / Clear)."""
        if self.history is None or job.item_id is None or job.status in ACTIVE:
            return
        if self._plan_keeps(job.item_id):          # (v3.0 Phase 2) kept for the Plan: only hidden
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

    # ----- updates: vdl_ctl_update.UpdateMixin / about
    def show_about(self):
        AboutView().open()

    # ----- adding links: vdl_ctl_downloads.DownloadsMixin (_start_batch, _job_changed stay here)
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
            self._say_soon(tr("Already downloaded before: {title}. "
                              "To get it again: Preview, then Get", title=job.title))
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

    # ----- moved to mixins of Root (v2.9.0, WP4), unchanged:
    #   subtitles: vdl_ctl_subtitles.SubtitlesMixin
    #   collect (preview before downloading): vdl_ctl_collect.CollectMixin
    #   row buttons: vdl_ctl_downloads.DownloadsMixin
    #   library, playing, pictures, Continue Watching, Spaces, the More menu,
    #   the details pane and older downloads: vdl_ctl_library.LibraryMixin
    #   small dialogs shared by the Library menus: vdl_dialogs.DialogsMixin

    # ----- wide windows (desktop, tablets): side navigation + details pane
    WIDE_DP = 900

    def _check_wide(self):
        wide = Window.width >= dp(self.WIDE_DP)
        if wide != self.wide:
            self.wide = wide
            self._library_dirty = True

    # ----- screen refresh (Activity row data: vdl_ctl_downloads.DownloadsMixin)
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
            parts.append(tr("{moving} downloading", moving=moving)
                         + (f"  -  [b]{core.human_size(speed)}/s[/b]" if speed else ""))
        if queued:
            parts.append(tr("{queued} queued", queued=queued))
        if waiting:
            parts.append(tr("{waiting} waiting", waiting=waiting))
        if paused:
            parts.append(tr("{paused} paused", paused=paused))
        if failed:
            parts.append(tr("[color={color}]{failed} failed[/color]", color=ui.RED, failed=failed))
        self.activity_summary = "  -  ".join(parts)
        busy = moving + queued + waiting
        self.activity_badge = str(busy) if busy else ""
        if self._library_dirty and self.tab == "library":
            self._refresh_library()
        if self.tab == "plan":                     # (v3.0 Phase 2)
            self._plan_tick()
        self._refresh_collect()


def open_history(folder):
    """
    The history database, after start-up recovery -> (history or None,
    a message for the user or ""). VDL always starts, even without it.
    """
    try:
        history = vdl_store.Store.open_in(folder)
    except vdl_store.StoreLocked:
        print("VDL: another VDL window is open - this one keeps no history")
        return None, tr("Your Library is open in another VDL window.")
    except vdl_store.HistoryUnavailable as e:
        print("VDL: history unavailable:", repr(e.__cause__ or e))
        return None, tr("Your Library can't be opened right now: {error}. "
                        "Nothing was deleted - your downloads and their files are safe.", error=e)
    except Exception as e:                      # never stop VDL from starting
        print("VDL: history unavailable:", repr(e))
        return None, (tr("Your Library can't be opened right now. "
                      "Nothing was deleted - your downloads and their files are safe."))
    problem = ""
    try:
        if history.reset_reason:
            print("VDL:", history.reset_reason)
            problem = (tr("VDL's Library file was damaged, so a new one was started. "
                       "Your downloaded files are not affected."))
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

    def on_start(self):
        if self.listen_for_links and not core.IS_ANDROID:
            self._setup_desktop_links()
            # Like on the phone: one aria2 for the whole session, started now while
            # idle, so torrents start with a warm DHT and keep their peers between
            # batches (it used to be a cold aria2 per batch on the desktop)
            core.SHARE_ARIA2 = True
            core.prestart_aria2(self.root_widget.default_folder(),
                                os.path.join(self.user_data_dir, "aria2"))

    listen_for_links = False        # set when started as the desktop app (not in tests)
    _link_listener = None

    def _setup_desktop_links(self):
        """Take magnet / web links from the browser (vdl_desktop.py)."""
        import vdl_desktop
        self._link_listener = vdl_desktop.LinkListener(self._on_desktop_links)
        self._link_listener.start()
        if DESKTOP_LINKS:                   # the link VDL was started with
            Clock.schedule_once(lambda dt: self._on_desktop_links(DESKTOP_LINKS), 0.5)

    @mainthread
    def _on_desktop_links(self, text):
        # Like a tapped link on Android: start right away (joining running downloads)
        root = getattr(self, "root_widget", None)
        if root is None:
            return
        try:
            Window.raise_window()           # bring VDL in front of the browser
        except Exception:
            pass
        root.add_links(text)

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
        live = getattr(getattr(self, "root_widget", None), "ids", {}).get("live_view")
        if live is not None:
            live.close()
        if self._link_listener is not None:
            self._link_listener.stop()
        if not core.IS_ANDROID:
            core.stop_shared_aria2()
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
            # (v3.0 Phase 3) the player can save its position a few seconds after
            # VDL came back (seen on the emulator): look again shortly after
            for delay in vdl_plan.HAND_BACK_RECHECKS:
                Clock.schedule_once(lambda dt: self.root_widget and self.root_widget.apply_player_results(),
                                    delay)
            self.root_widget.recheck_files()              # (v3.0 Phase 3)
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
    app = VDLApp()
    if not core.IS_ANDROID:
        fit_desktop_window()
        app.listen_for_links = True
    app.run()
