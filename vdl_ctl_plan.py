"""
vdl_ctl_plan.py - the Plan screen on Root (v3.0 Phase 2): Continue, Up next
and Done, plus the two ways in - "Add to Up next" (Library item menu) and
"Later" (Collect).

PlanMixin is a plain mixin of Root, like the other vdl_ctl_* mixins: no
state of its own beyond a few private attributes set on first use, no
__init__ and no Kivy properties (the screen's rows are built here into the
KV container `plan_box`). The rules - which section an entry is in, the
order, the words for "how far" - are in vdl_plan.py (no Kivy); the data is
Store.plan_* (vdl_store.py). The Library's Continue Watching strip reads
Store.plan_continue, the same list as Plan > Continue.
"""

import os
import time

from kivy.factory import Factory
from kivy.metrics import dp

import vdl_core as core
import vdl_files
import vdl_plan
import vdl_player
import vdl_store
import vdl_thumbs
import vdl_ui as ui
from vdl_ctl_library import PLAYER_KEYS
from vdl_i18n import tr

PLAN_TICK = 2.0                        # seconds between checks while the Plan is on screen
MAIN_FILE_KEEP = 30.0                  # seconds a torrent folder's main file is remembered
ACTIVITY_HIDDEN = "plan_hidden_from_activity"   # item meta: cleared from Activity, kept in the Plan
WAITING_STATES = (vdl_store.QUEUED, vdl_store.STARTING, vdl_store.PAUSED,
                  vdl_store.RETRY_WAIT, vdl_store.WAITING_NETWORK)


def _ago(when):
    """'today', '3 days ago' ... translated."""
    text = vdl_plan.ago(when)
    if not text:
        return ""
    if text == "today":
        return tr("today")
    if text == "yesterday":
        return tr("yesterday")
    n = text.split()[0]
    if text.endswith(" days ago"):
        return tr("{n} days ago", n=n)
    if text.endswith(" weeks ago"):
        return tr("{n} weeks ago", n=n)
    if text.endswith(" week ago"):
        return tr("1 week ago")
    return text                                         # a date


class PlanMixin:
    """Root's Plan screen and the Add to Up next / Later actions."""

    # ----- reading
    def _in_plan(self, item_id):
        """True when the download is in the Plan (never raises: False when unsure)."""
        if self.history is None or item_id is None:
            return False
        try:
            return self.history.plan_get(item_id) is not None
        except Exception as e:
            print("VDL: could not read the Plan:", e)
            return False

    # ----- Activity (v3.0 Phase 2): a failed / cancelled download that is in the Plan is kept when
    # it is cleared from Activity (the Plan still offers Retry); it is marked so that it does not
    # come back to Activity at the next start. Retry from the Plan removes the mark.
    def _plan_keeps(self, item_id):
        """main.Root._forget: True when the download stays for the Plan (and is only hidden)."""
        if not self._in_plan(item_id):
            return False
        try:
            item = self.history.get(item_id)
            if item and item["state"] in (vdl_store.FAILED, vdl_store.CANCELLED):
                self.history.update(item_id, meta=dict(item.get("meta") or {}, **{ACTIVITY_HIDDEN: True}))
        except Exception as e:
            print("VDL: could not hide the download from Activity:", e)
        return True

    def _plan_activity_items(self, items):
        """main.Root._restore_history: leave out what was cleared from Activity and kept in the Plan."""
        try:
            planned = self.history.planned_ids()
        except Exception as e:
            print("VDL: could not read the Plan:", e)
            return items
        return [i for i in items
                if not (i["id"] in planned and (i.get("meta") or {}).get(ACTIVITY_HIDDEN))]

    def _plan_has_links(self, urls):
        """vdl_ctl_collect.collect_links: is one of these links waiting in the Plan (Collect "Later")?"""
        try:
            planned = self.history.planned_ids() if self.history is not None else set()
            return any((self.history.find_pending(u) or {}).get("id") in planned for u in urls)
        except Exception as e:
            print("VDL: could not read the Plan:", e)
            return False

    def _plan_entries(self):
        if self.history is None:
            return []
        try:
            return self.history.plan_entries()
        except Exception as e:
            print("VDL: could not read the Plan:", e)
            return []

    def _plan_main_file(self, path):
        """vdl_files.main_file for a row, remembered for a while: for a torrent folder it searches
        the whole folder, too slow to repeat every PLAN_TICK for every row."""
        if not os.path.isdir(path):
            return path
        cache = getattr(self, "_plan_main_files", None)
        if cache is None:
            cache = self._plan_main_files = {}
        now = time.time()
        hit = cache.get(path)
        if hit is None or now - hit[0] > MAIN_FILE_KEEP:
            if len(cache) > 500:
                cache.clear()
            hit = cache[path] = (now, vdl_files.main_file(path))
        return hit[1]

    def _plan_job(self, item_id):
        """The live download of an item (Activity), or None."""
        for job, _ in self.rows.values():
            if getattr(job, "item_id", None) == item_id:
                return job
        return None

    # ----- what one row says and offers
    def _plan_row(self, entry, where):
        """-> dict(title, sub, action, action_label, action2, action2_label, progress, missing)."""
        state = entry["state"]
        row = {"title": entry.get("title") or entry.get("url") or "", "sub": "", "action": "",
               "action_label": "", "action2": "", "action2_label": "", "progress": 0.0, "missing": False}
        path = entry.get("file_path")
        target = self._plan_main_file(path) if path else None
        if state == vdl_store.PENDING:
            row["sub"] = tr("Not downloaded yet")
            row.update(action="get", action_label=tr("Get"))
        elif state in vdl_store.RUNNING_STATES:
            job = self._plan_job(entry["id"])
            pct = int(job.percent or 0) if job is not None else 0
            row["sub"] = tr("Downloading {pct} %", pct=pct) if pct else tr("Downloading...")
        elif state in WAITING_STATES:
            row["sub"] = tr("Waiting to download - see Activity")
        elif state in (vdl_store.FAILED, vdl_store.CANCELLED, vdl_store.SKIPPED):
            row["sub"] = tr("Download stopped")
            row.update(action="retry", action_label=tr("Retry"))
        elif state == vdl_store.MISSING or not target or not os.path.exists(target):
            row["sub"] = tr("File not found - it was deleted or moved")
            row["missing"] = True
            if vdl_plan.can_download_again(entry):                       # (v3.0 Phase 3)
                row.update(action="again_download", action_label=tr("Get again"))
        else:
            playable = vdl_player.can_play_in_vdl(target)
            if where == vdl_plan.CONTINUE:
                left = vdl_plan.time_left(entry)
                if left is not None:
                    row["sub"] = (tr("{minutes} min left", minutes=left // 60) if left >= 60
                                  else tr("{left} s left", left=left))
                    row["progress"] = vdl_plan.progress(entry)
                else:
                    row["sub"] = tr("Opened {when}", when=_ago(entry.get("plan_started_at")))
                    row.update(action2="done", action2_label=tr("Done"))      # (VDL can't know the end)
                row.update(action="play", action_label=tr("Continue") if playable else tr("Open"))
            elif where == vdl_plan.DONE:
                row["sub"] = tr("Finished {when}", when=_ago(entry.get("plan_done_at")))
                row.update(action="again", action_label=tr("Play again") if playable else tr("Open"))
            else:
                parts = [entry.get("site"), tr("added {when}", when=_ago(entry.get("plan_added_at")))]
                row["sub"] = "  -  ".join(p for p in parts if p)
                row.update(action="play", action_label=tr("Play") if playable else tr("Open"))
        return row

    # ----- building the screen
    def refresh_plan(self, force=True):
        """Build the Plan screen from the history (only when something changed, unless force)."""
        box = self.ids.get("plan_box")
        if box is None:
            return
        entries = self._plan_entries()
        query = getattr(self, "_plan_query", "")
        shown = [e for e in entries if vdl_plan.matches(e, query)]
        sections = vdl_plan.split(shown)
        done_open = getattr(self, "_plan_done_open", False)
        done_limit = getattr(self, "_plan_done_limit", vdl_plan.DONE_PAGE)
        n_done = len(sections[vdl_plan.DONE])
        # (rows are worked out only for what is on screen: Done is folded, then shown 50 at a time)
        visible = dict(sections, **{vdl_plan.DONE: sections[vdl_plan.DONE][:done_limit] if done_open else []})
        rows = {where: [(e, self._plan_row(e, where)) for e in visible[where]] for where in vdl_plan.SECTIONS}
        signature = (len(entries), n_done, query, done_open, done_limit, self.wide,
                     tuple((where, e["id"], tuple(sorted(r.items())))
                           for where in vdl_plan.SECTIONS for e, r in rows[where]))
        if not force and signature == getattr(self, "_plan_signature", None):
            return
        self._plan_signature = signature
        self._plan_entries_by_key = {f"plan:{e['id']}": e for e in entries}
        search = self.ids.get("plan_search")
        if search is not None:
            show = len(entries) >= vdl_plan.SEARCH_FROM or bool(query)
            search.height, search.opacity, search.disabled = (dp(44), 1, False) if show else (0, 0, True)
        box.clear_widgets()
        if not entries:
            self._plan_empty(box)
            return
        if not shown:
            box.add_widget(Factory.EmptyNote(text=tr("Nothing in your Plan matches \"{query}\".", query=query),
                                             size_hint_y=None, height=dp(60)))
            return
        for where, heading in ((vdl_plan.CONTINUE, tr("CONTINUE")), (vdl_plan.UP_NEXT, tr("UP NEXT"))):
            if rows[where]:
                box.add_widget(Factory.SectionLabel(text=f"{heading}  ({len(rows[where])})", height=dp(30)))
                for e, r in rows[where]:
                    box.add_widget(self._plan_widget(e, r, where))
        if n_done:
            n = n_done
            header = ui.FlatButton(text=tr("DONE  ({n})", n=n) + "  -  " + (tr("Hide") if done_open else tr("Show")),
                                   size_hint_y=None, height=dp(44), font_size="13sp", bold=True)
            header.style = "ghost"
            header.bind(on_release=lambda b: self.plan_toggle_done())
            box.add_widget(header)
            if done_open:
                for e, r in rows[vdl_plan.DONE]:
                    box.add_widget(self._plan_widget(e, r, vdl_plan.DONE))
                if n > done_limit:
                    more = ui.FlatButton(text=tr("Show more"), size_hint_y=None, height=dp(44), font_size="13sp")
                    more.bind(on_release=lambda b: self.plan_show_more())
                    box.add_widget(more)
        if not rows[vdl_plan.CONTINUE] and not rows[vdl_plan.UP_NEXT]:
            box.add_widget(Factory.EmptyNote(
                text=tr("Nothing to continue and nothing up next. Use \"Add to Up next\" in the Library "
                        "or \"Later\" in Collect to save something for later."),
                size_hint_y=None, height=dp(80)))

    def _plan_empty(self, box):
        box.add_widget(Factory.EmptyNote(
            text=tr("Your Plan is empty.\n\nSave videos and music for later with \"Add to Up next\" "
                    "in the Library, or \"Later\" on a link in Collect.\nWhat you start watching "
                    "in VDL appears here too, so you can continue where you stopped."),
            size_hint_y=None, height=dp(170)))
        go = ui.FlatButton(text=tr("Go to Library"), size_hint=(None, None), size=(dp(180), dp(44)),
                           pos_hint={"center_x": 0.5})
        go.style = "primary"
        go.bind(on_release=lambda b: self.show_tab("library"))
        box.add_widget(go)

    def _plan_widget(self, entry, row, where):
        key = f"plan:{entry['id']}"
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        thumb = vdl_thumbs.usable(entry.get("library_thumb")) or (
            meta.get("thumb") if entry["state"] == vdl_store.PENDING and meta.get("thumb") else "")
        return ui.PlanRow(key=key, title=row["title"], sub=row["sub"], thumb=thumb or "",
                          icon="activity" if entry.get("category") in ("Video", "Audio") else "library",
                          progress=row["progress"], missing=row["missing"],
                          action=row["action"], action_label=row["action_label"],
                          action2=row["action2"], action2_label=row["action2_label"],
                          section=where)

    def _plan_tick(self):
        """Called by the screen refresh while the Plan is shown: rebuild when something changed."""
        now = time.time()
        if now - getattr(self, "_plan_last_tick", 0) < PLAN_TICK:
            return
        self._plan_last_tick = now
        self.refresh_plan(force=False)

    def plan_search(self, text):
        self._plan_query = text.strip()
        self.refresh_plan(force=False)

    def plan_toggle_done(self):
        self._plan_done_open = not getattr(self, "_plan_done_open", False)
        self._plan_done_limit = vdl_plan.DONE_PAGE
        self.refresh_plan()

    def plan_show_more(self):
        self._plan_done_limit = getattr(self, "_plan_done_limit", vdl_plan.DONE_PAGE) + vdl_plan.DONE_PAGE
        self.refresh_plan()

    # ----- acting on one row
    def _plan_entry(self, key):
        entry = getattr(self, "_plan_entries_by_key", {}).get(key)
        if entry is None or self.history is None:
            return None
        return entry if self.history.get(entry["id"]) is not None else None

    def plan_action(self, key, action):
        """A row's button: play / get / retry / again / done."""
        entry = self._plan_entry(key)
        if entry is None:
            return
        item_id = entry["id"]
        try:
            if action == "play":
                self._plan_play(entry)
            elif action == "again":
                self.history.plan_play_again(item_id)
                self._plan_play(entry, from_start=True)
            elif action == "get":
                self._plan_download(entry)
            elif action == "retry":
                self._plan_download(entry)
            elif action == "again_download":
                self.download_again(entry)
            elif action == "done":
                self.history.plan_mark_done(item_id)
                self.say(tr("Marked as done"))
            elif action == "up_next":
                self.history.plan_to_up_next(item_id)
                self.say(tr("Moved to Up next"))
            elif action == "restart":
                self._plan_play(entry, from_start=True)
            elif action == "remove":
                self.history.plan_remove(item_id)
                self.say(tr("Removed from your Plan. It is still in your Library."))
        except Exception as e:
            print("VDL: Plan action failed:", repr(e))
            self.say(tr("That didn't work - please try again"))
        self._library_dirty = True
        self.refresh_plan()

    def _plan_play(self, entry, from_start=False):
        """Play / open it like the Library does; a player VDL can't follow marks it 'Opened'."""
        path = entry.get("file_path")
        target = vdl_files.main_file(path) if path else None
        if not target or not os.path.exists(target):
            self.say(tr("The file was deleted or moved"))
            return
        follows = (core.IS_ANDROID and vdl_player.can_play_in_vdl(target)
                   and PLAYER_KEYS.get(self.player_label, vdl_player.DEFAULT_PREFERENCE) == "vdl")
        if not follows:
            self.history.plan_opened(entry["id"])
        item = self.history.get(entry["id"])
        if item is not None:
            self._play_safely(item, from_start, None)

    def _plan_has_subtitles(self, entry, row):
        """Subtitles in the row menu: downloaded videos VDL can play (as in Library > More)."""
        if entry["state"] != vdl_store.DONE or row["missing"] or entry.get("category") == "Audio":
            return False
        target = vdl_files.main_file(entry.get("file_path") or "")
        return bool(target) and vdl_player.can_play_in_vdl(target)

    def _plan_subtitles(self, entry):
        """The Library's Subtitles sheet, unchanged: it finds the entry under its Library key."""
        item = self.history.get(entry["id"])
        if item is not None:
            key = f"lib:{item['id']}"
            self.library_items[key] = item         # (the Library list may be filtered or not built yet)
            self.subtitles_menu(key)

    def download_again(self, entry, from_plan=True):
        """
        (v3.0 Phase 3) A download whose file was deleted or moved: get the same
        link again into the same entry, so its Plan place, Spaces, position and
        subtitle choice are kept (the engine re-queues a 'missing' entry).
        """
        item = self.history.get(entry["id"]) if self.history is not None else None
        if item is None or not vdl_plan.can_download_again(item):
            return
        if item["state"] == vdl_store.DONE:
            path = item.get("file_path")
            target = vdl_files.main_file(path) if path else None
            if target and os.path.exists(target):
                return                                     # (the file is there after all)
            self.history.transition(item["id"], vdl_store.MISSING, detail="file not found")
        self._plan_download(item, tr("Downloading again - it stays in your Plan") if from_plan
                            else tr("Downloading again - see Activity"))

    def _plan_download(self, entry, message=None):
        item = self.history.get(entry["id"])
        if item is None:
            return
        if core.is_downloading(item["url"]):
            self.say(tr("Already downloading"))
            return
        if (item.get("meta") or {}).get(ACTIVITY_HIDDEN):         # shown in Activity again from now on
            meta = {k: v for k, v in item["meta"].items() if k != ACTIVITY_HIDDEN}
            self.history.update(item["id"], meta=meta)
            item = self.history.get(item["id"])
        self._submit([item])
        self._mark_collect_dirty()
        self.say(message or tr("Downloading: {title} - it stays in your Plan",
                               title=item.get("title") or item["url"]))

    def plan_menu(self, key):
        """A row's menu (tap on the row): what can be done with it in its section."""
        entry = self._plan_entry(key)
        if entry is None:
            return
        where = vdl_plan.section(entry)
        row = self._plan_row(entry, where)
        buttons = []
        if row["action"]:
            label = tr("Download again") if row["action"] == "again_download" else row["action_label"]
            buttons.append((label, lambda: self.plan_action(key, row["action"]), "primary"))
        if where == vdl_plan.CONTINUE and vdl_plan.has_position(entry) and not row["missing"]:
            buttons.append((tr("Play from the beginning"), lambda: self.plan_action(key, "restart"), "ghost"))
        if self._plan_has_subtitles(entry, row):                         # (v3.0 Phase 3)
            buttons.append((tr("Subtitles"), lambda: self._plan_subtitles(entry), "ghost"))
        if where != vdl_plan.DONE and entry["state"] in (vdl_store.DONE, vdl_store.MISSING):
            buttons.append((tr("Mark as done"), lambda: self.plan_action(key, "done"), "ghost"))
        if where != vdl_plan.UP_NEXT and entry["state"] in (vdl_store.DONE, vdl_store.MISSING):
            buttons.append((tr("Move to Up next"), lambda: self.plan_action(key, "up_next"), "ghost"))
        buttons.append((tr("Remove from Plan"), lambda: self.plan_action(key, "remove"), "ghost"))
        note = ""
        if row["missing"]:
            note = (tr("The file was deleted or moved. Download it again, or remove it from your Plan.")
                    if row["action"] == "again_download"
                    else tr("The file was deleted or moved. You can remove it from your Plan."))
        self._sheet(row["title"] or tr("Plan"), buttons, note=note)

    # ----- the ways in: Library "Add to Up next", Collect "Later"
    def _plan_button(self, key, entry):
        """The Library item menu's Plan entry: Add to Up next, or Remove from Plan."""
        if self._in_plan(entry["id"]):
            return (tr("Remove from Plan"), lambda: self.plan_from_library(key, False), "ghost")
        return (tr("Add to Up next"), lambda: self.plan_from_library(key, True), "ghost")

    def plan_from_library(self, key, add):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict) or self.history is None:
            return
        try:
            if add:
                added = self.history.plan_add(entry["id"])
                if not added:
                    self.say(tr("Already in your Plan"))
                elif self.history.plan_section(entry["id"]) == vdl_plan.CONTINUE:   # (it was started)
                    self.say(tr("Added to your Plan - in Continue, where you stopped"))
                else:
                    self.say(tr("Added to Up next - see Plan"))
            else:
                self.history.plan_remove(entry["id"])
                self.say(tr("Removed from your Plan. It is still in your Library."))
        except Exception as e:
            print("VDL: could not change the Plan:", repr(e))
            self.say(tr("That didn't work - please try again"))
            return
        self._library_dirty = True
        if self.wide and self.detail_key == key:
            self.show_detail(key)                       # (the details pane's button changes)

    def collect_later(self, key):
        """Collect > Later: keep the link for later in Plan > Up next (it leaves Collect).
        A link already in the Library, or already downloading, plans that download instead."""
        item = self.collect_items.get(key)
        if item is None or self.history is None:
            return
        meta = item.get("meta") or {}
        try:
            duplicate = (meta.get("duplicate") or {}).get("id")
            active = self.history.find_active(item["url"])
            target = duplicate or (active["id"] if active else None)
            if target and self.history.get(target):
                added = self.history.plan_add(target)
                self.collector.remove(item["id"])        # (one link, one place)
                self.say(tr("Already downloaded - added to Up next") if duplicate and added
                         else tr("Added to Up next - see Plan") if added else tr("Already in your Plan"))
            else:
                added = self.history.plan_add(item["id"])
                self.say(tr("Saved for later - see Plan > Up next") if added else tr("Already in your Plan"))
        except Exception as e:
            print("VDL: could not save for later:", repr(e))
            self.say(tr("That didn't work - please try again"))
            return
        self._mark_collect_dirty()
