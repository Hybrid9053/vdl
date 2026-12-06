"""
vdl_ctl_downloads.py - downloads on Root: adding links (paste, the input
box), the Activity rows and their buttons (pause, resume, retry, cancel,
remove), a download's details, Clear finished / Pause all / Cancel all, and
the data behind each Activity row.

v2.9.0 (WP4): moved unchanged from Root in main.py, with the job-state
groups WAITING, ACTIVE and FINISHED, which main.py imports back.
DownloadsMixin is a plain mixin of Root: the methods run with the same
`self` (the Root widget) as before; it has no state, no __init__ and no
Kivy properties of its own. _start_batch and _job_changed stay in Root
(main.py). The download engine itself is unchanged in vdl_core.py.
"""

import time

from kivy.core.clipboard import Clipboard
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.utils import get_color_from_hex as hexc

import vdl_core as core
import vdl_player
import vdl_store
import vdl_ui as ui
from vdl_i18n import tr

WAITING = (core.RETRY_WAIT, core.WAITING_NETWORK)
ACTIVE = (core.QUEUED, core.WORKING, core.MERGING)
FINISHED = (core.DONE, core.SKIPPED, core.MISSING)      # these live in the Library


class DownloadsMixin:
    """Root's downloads: adding links, Activity rows and buttons (moved unchanged from main.py)."""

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
            self.say(tr("That doesn't look like a link (http://, https:// or magnet:)"))
            return False
        new = [u for u in urls if not core.is_downloading(u)]
        if not new:
            self.say(tr("Already downloading - see Activity"))
            self.show_tab("activity")
            return True
        self._submit(new)
        n, skipped = len(new), len(urls) - len(new)
        self.say(tr("Added {n} link{s}", n=n, s='s' if n != 1 else '') + (
            tr(" ({skipped} already downloading)", skipped=skipped) if skipped else ""))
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
            self.say(tr("Already downloading"))
            return
        self._submit([item] if item else [job.url])
        self.say(tr("Resuming...") if job.status == core.PAUSED else tr("Trying again..."))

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
        lines = [f"[b]{esc(job.title)}[/b]", "", tr("Status: {status}", status=esc(job.status_text())),
                 tr("Link: {url}", url=esc(job.url))]
        if job.error:
            lines += ["", tr("[b]Error[/b]"), esc(job.error)]
        if job.filepath:
            lines += ["", tr("Saved to: {path}", path=esc(job.filepath))]
        if job.resumable is not None and job.status not in FINISHED:
            lines += ["", tr("If paused or interrupted: ") + (
                tr("continues where it stopped") if job.resumable else tr("starts again from the beginning"))]
        label = Label(text="\n".join(lines), markup=True, font_size="13sp", halign="left",
                      valign="top", size_hint_y=None, color=hexc(ui.WHITE))
        label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                   texture_size=lambda w, v: setattr(w, "height", v[1]))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(label)
        content = BoxLayout(orientation="vertical", spacing=dp(10))
        content.add_widget(scroll)
        popup = Popup(title=tr("Download details"), content=content, size_hint=(0.92, 0.6),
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
        self.say(tr("Pausing all downloads - tap Resume to continue"))

    def cancel_all(self):
        for manager in self.managers:
            manager.cancel()
        self._cancel_time = time.time()

    def _batch_over(self, manager):
        # A job stuck on a network request may not notice Cancel at once:
        # treat cancelled batches as over after a few seconds (they won't start).
        return manager._finished or (manager.cancelled and self._cancel_time
                                     and time.time() - self._cancel_time > 8)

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

    def _row_data(self, job, manager):
        status = job.status_text()
        bar, status_color = ui.PROGRESS["active"], ui.MUTED
        progress = job.percent / 100.0 if job.status == core.WORKING else 0
        over = self._batch_over(manager)
        a1 = a2 = ""
        s1 = s2 = "ghost"
        if job.status in ACTIVE and (job.stop_requested or manager.cancelled):
            pausing = job.pause_requested and not manager.cancelled
            status = (tr("Paused") if pausing else tr("Cancelled")) if over else (
                tr("Pausing...") if pausing else tr("Cancelling..."))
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
