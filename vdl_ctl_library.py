"""
vdl_ctl_library.py - the Library on Root: search and filters, a download's
actions (open, share, play, remove), playing (VDL's player or another app),
Library pictures and Continue Watching, Spaces (create, rename, delete,
add/remove items), the More menu and details pane of one download, and
finding older downloads.

v2.9.0 (WP4): moved unchanged from Root in main.py, with PLAYER_LABELS and
PLAYER_KEYS, which main.py imports back. LibraryMixin is a plain mixin of
Root: the methods run with the same `self` (the Root widget) as before; it
has no state, no __init__ and no Kivy properties of its own. The history
database, the player and the older-downloads finder are unchanged in
vdl_store.py, vdl_player.py and vdl_legacy.py.
"""

import os
import threading
import time

from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp

import vdl_core as core
import vdl_files
import vdl_legacy
import vdl_net
import vdl_plan
import vdl_player
import vdl_store
import vdl_subtitles as subs
import vdl_thumbs
import vdl_ui as ui
from vdl_android import android_public_dir
from vdl_ctl_downloads import FINISHED
from vdl_ctl_storage import _in_background
from vdl_i18n import tr

PLAYER_LABELS = {"vdl": "In VDL", "ask": "Ask every time", "external": "In another app"}
PLAYER_KEYS = {v: k for k, v in PLAYER_LABELS.items()}




# (v3.0 Phase 3) a missing download from a web link: "Get again" instead of "Remove"
GET_AGAIN_ACTIONS = ("Get again", "primary", "More", "ghost")

class LibraryMixin:
    """Root's Library, player hand-off, Spaces, details and older downloads (moved unchanged from main.py)."""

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
            elif action == "Get again":                       # (v3.0 Phase 3) the file is gone
                self.download_again(entry, from_plan=False)
                self._search_now()
            elif action == "More":
                self.item_menu(key)
        except vdl_files.FileProblem as e:
            self.say(str(e))
            if "deleted or moved" in str(e):
                self._mark_missing(entry)
        except Exception as e:
            print("VDL: could not open the file:", e)
            self.say(tr("Could not open the file"))

    # ----- playing downloads (vdl_player)
    def play(self, entry, from_start=False, choice=None):
        """Play a download: VDL's player, another app or (desktop) the default player."""
        item = entry if isinstance(entry, dict) else None
        path = item.get("file_path") if item else entry.filepath
        target = vdl_files.main_file(path) if path else None
        if not target or not os.path.exists(target):
            raise vdl_files.FileProblem(tr("The file was deleted or moved"))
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
                               lang=self._preferred_subtitle_language(), subtitle_choice=choice,
                               artwork=vdl_thumbs.usable(item.get("library_thumb")))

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
        self._sheet(title or tr("Play"), [
            (tr("Play in VDL"), lambda: self._play_safely(entry, from_start, "vdl"), "primary"),
            (tr("Open with another app"), lambda: self._play_safely(entry, from_start, "external"), "ghost")])

    def _play_safely(self, entry, from_start, choice):
        try:
            self.play(entry, from_start=from_start, choice=choice)
        except vdl_files.FileProblem as e:
            self.say(str(e))
        except Exception as e:
            print("VDL: could not play:", e)
            self.say(tr("Could not play this file"))

    def apply_player_results(self):
        """Positions etc. the player screen left behind (called when VDL comes back)."""
        if self.history is None:
            return
        try:
            folder = vdl_player.hand_back_dir(App.get_running_app().user_data_dir)
            if vdl_player.apply_hand_backs(self.history, folder):
                self._library_dirty = True
                self._redraw_open_screen()          # (v3.0 Phase 3) it can arrive after VDL came back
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
        self.say(tr("Removed from the Library (the file is kept)"))
        self._search_now()

    def recheck_files(self):
        """
        (v3.0 Phase 3) Notice files deleted or put back while VDL runs: the start-up
        check, again when the Library or Plan is opened or VDL comes back (at most
        once a minute; on a thread, so a slow memory card never holds up the screen).
        """
        history = self.history
        if history is None:
            return

        def done(changed, error):
            if error is not None:
                print("VDL: file check failed:", repr(error))
            if changed:
                self._library_dirty = True
                self._redraw_open_screen()
        _in_background(history.check_files_if_due, done)

    def _redraw_open_screen(self):
        """(v3.0 Phase 3) Show new positions / file states on the Library or Plan if open."""
        if self.tab == "library":
            self._refresh_library()
        elif self.tab == "plan":
            self.refresh_plan()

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
            parts = ([tr("CC")] if cc and not missing else []) + ([site] if site else [])
            if missing:
                parts.append(tr("file was deleted or moved"))
            elif skipped:
                parts.append(tr("already downloaded before"))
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
            if missing and isinstance(entry, dict) and vdl_plan.can_download_again(entry):
                actions = GET_AGAIN_ACTIONS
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
        self.library_summary = (f"{n} {tr('found') if filtered else tr('download') + ('s' if n != 1 else '')}"
                                + (f"  -  {core.human_size(total)}" if total else "") if n else "")
        self.library_empty = (tr("Nothing matches - try other words or All.") if filtered else
                              self.history_problem or tr("Finished downloads appear here."))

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
                rows = [r for r in self.history.plan_continue(10)
                        if r.get("file_path") and os.path.exists(vdl_files.main_file(r["file_path"]) or "")]
            except Exception as e:
                print("VDL: could not read Continue Watching:", e)
        for r in rows:
            pos, dur = r.get("position_ms") or 0, r.get("duration_ms") or 0
            left = max(0, (dur - pos) // 1000) if dur else 0
            sub = (tr("{minutes} min left", minutes=left // 60) if left >= 60
                   else tr("{left} s left", left=left)) if dur else ""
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
        chips = [(tr("All"), -1)] + [(f"{sp['name']}  {sp['count']}" if sp["count"] else sp["name"], sp["id"])
                                 for sp in spaces]
        for text, space_id in chips:
            chip = ui.SpaceChip(text=text, space_id=space_id, font_size="12sp", size_hint_x=None)
            chip.style = "primary" if space_id == self.library_space else "ghost"
            chip.bind(texture_size=lambda c, v: setattr(c, "width", v[0] + dp(24)))
            chip.bind(on_release=lambda c: self.set_library_space(c.space_id))
            box.add_widget(chip)
        edit = ui.FlatButton(text=tr("Edit Spaces"), font_size="12sp", size_hint_x=None)
        edit.bind(texture_size=lambda c, v: setattr(c, "width", v[0] + dp(24)))
        edit.bind(on_release=lambda c: self.manage_spaces())
        box.add_widget(edit)

    def set_library_space(self, space_id):
        self.library_space = space_id
        self._search_now()

    def _library_changed(self):
        self._search_now()

    # Spaces: create, rename, delete (downloads and files always stay)
    def manage_spaces(self):
        if self.history is None:
            return
        try:
            spaces = self.history.spaces()
        except Exception as e:
            print("VDL: could not read Spaces:", e)
            return
        buttons = [(tr("New Space"), self._new_space, "primary")]
        for sp in spaces:
            buttons.append((sp["name"], lambda sp=sp: self._space_options(sp), "ghost"))
        self._sheet(tr("Spaces"), buttons,
                    note=tr("Group downloads your way. A download can be in several Spaces; "
                         "deleting a Space never deletes downloads or files."))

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
        self._ask_text(tr("New Space"), "", tr("Create"), create)

    def _space_options(self, sp):
        self._sheet(sp["name"], [
            (tr("Rename"), lambda: self._rename_space(sp), "ghost"),
            (tr("Delete"), lambda: self._delete_space(sp), "ghost"),
            (tr("Back"), self.manage_spaces, "ghost")])

    def _rename_space(self, sp):
        def rename(name):
            try:
                self.history.rename_space(sp["id"], name)
            except vdl_store.StoreError as e:
                self.say(str(e).capitalize())
                return
            self._library_changed()
        self._ask_text(tr("Rename Space"), sp["name"], tr("Rename"), rename)

    def _delete_space(self, sp):
        n = sp.get("count") or 0
        note = (tr("Its {n} download{s} stay{s2} in your Library and the files are not touched.",
                   n=n, s='s' if n != 1 else '', s2='s' if n == 1 else '')
                if n else tr("It is empty. Your files are not touched."))

        def delete():
            try:
                self.history.delete_space(sp["id"])
            except Exception as e:
                print("VDL: could not delete the Space:", e)
                return
            self.say(tr('Space "{name}" deleted', name=sp['name']))
            self._library_changed()
        self._confirm(tr('Delete "{name}"?', name=sp['name']), note, tr("Delete Space"), delete)

    # one download: the More menu
    def _item_actions(self, key, entry, with_play=False):
        """The actions for one download: the More menu (phones) and the details pane share them."""
        path = entry.get("file_path")
        target = vdl_files.main_file(path) if path else None
        exists = bool(target and os.path.exists(target))
        playable = exists and vdl_player.can_play_in_vdl(target)
        buttons = []
        if not exists and isinstance(entry, dict) and vdl_plan.can_download_again(entry):
            buttons.append((tr("Download again"), lambda: self._act(key, "Get again"), "primary"))
        if with_play and exists:
            buttons.append((tr("Play") if playable else tr("Open"),
                            lambda: self._act(key, "Play" if playable else "Open"), "primary"))
        if playable:
            try:
                pb = self.history.get_playback(entry["id"]) or {}
            except Exception:
                pb = {}
            if pb.get("position_ms"):
                buttons.append((tr("Play from the beginning"), lambda: self._act(key, "Play from start"), "ghost"))
            if core.IS_ANDROID:
                buttons.append((tr("Open with another app"), lambda: self._act(key, "Open with"), "ghost"))
        if exists:
            buttons.append((tr("Share") if core.IS_ANDROID else tr("Show in folder"),
                            lambda: self._act(key, "Share" if core.IS_ANDROID else "Folder"), "ghost"))
        if playable and entry.get("category") != "Audio":
            buttons.append((tr("Subtitles"), lambda: self.subtitles_menu(key), "ghost"))
        buttons.append((tr("Spaces"), lambda: self.item_spaces_menu(key), "ghost"))
        if self.history is not None and entry.get("state") == vdl_store.DONE:    # (v3.0 Phase 2) the Plan
            buttons.append(self._plan_button(key, entry))
        if not with_play:
            buttons.append((tr("Details"), lambda: self.row_details(key), "ghost"))
        if exists and self.history is not None:     # (v3.0) deleting the file is separate from removing
            buttons.append((tr("Delete file"), lambda: self.confirm_delete_file(key), "danger"))
        buttons.append((tr("Remove from Library"), lambda: self._confirm(
            tr("Remove from the Library?"), tr("Only the entry is removed from your Library. "
                                               "The file stays on your device."), tr("Remove"),
            lambda: self._act(key, "Remove")), "ghost"))
        return buttons

    def item_menu(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            return
        if self.wide:
            self.show_detail(key)
            return
        self._sheet(entry.get("title") or tr("Download"), self._item_actions(key, entry))

    # one download: the details pane (wide windows)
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
            lines.append(tr("Watched {pos_min}:{pos_sec:02d} of {dur_min}:{dur_sec:02d}",
                            pos_min=int(pos / 1000) // 60, pos_sec=int(pos / 1000) % 60,
                            dur_min=int(dur / 1000) // 60, dur_sec=int(dur / 1000) % 60))
        try:
            spaces = {sp["id"]: sp["name"] for sp in self.history.spaces()}
            names = [spaces[i] for i in self.history.item_spaces(entry["id"]) if i in spaces]
            if names:
                lines.append(tr("Spaces: ") + ", ".join(esc(n) for n in names))
        except Exception:
            pass
        if entry.get("has_subtitles") or self._has_sidecars(entry):
            lines.append(tr("Subtitles available"))
        if entry["state"] == vdl_store.MISSING:
            lines.append(tr("[color=#e08080]The file was deleted or moved[/color]"))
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
                buttons.append((tr("In {name}  -  tap to remove", name=sp['name']),
                                lambda sp=sp: self._space_change(entry, "remove", sp), "primary"))
            elif current is not None:
                buttons.append((tr("Move to {name}", name=sp['name']),
                                lambda sp=sp: self._space_change(entry, "move", sp, current), "ghost"))
            else:
                buttons.append((tr("Add to {name}", name=sp['name']),
                                lambda sp=sp: self._space_change(entry, "add", sp), "ghost"))
        if current is not None:
            others = [sp for sp in spaces if sp["id"] not in inside]
            if others:
                buttons.append((tr("Add to another Space instead of moving"),
                                lambda: self._space_add_only(entry, others), "ghost"))
        buttons.append((tr("New Space"), lambda: self._new_space(
            then=lambda sid: self._space_change(entry, "add", {"id": sid, "name": tr("the new Space")})), "ghost"))
        self._sheet(tr("Spaces"), buttons)

    def _space_add_only(self, entry, others):
        self._sheet(tr("Add to"), [(sp["name"], lambda sp=sp: self._space_change(entry, "add", sp), "ghost")
                               for sp in others])

    def _space_change(self, entry, how, sp, from_id=None):
        try:
            if how == "add":
                self.history.add_to_space(entry["id"], sp["id"])
                self.say(tr("Added to {name}", name=sp['name']))
            elif how == "remove":
                self.history.remove_from_space(entry["id"], sp["id"])
                self.say(tr("Removed from {name} (still in your Library)", name=sp['name']))
            else:
                self.history.move_to_space(entry["id"], from_id, sp["id"])
                self.say(tr("Moved to {name}", name=sp['name']))
        except Exception as e:
            print("VDL: could not change Spaces:", e)
            self.say(tr("Could not change Spaces"))
            return
        self._library_changed()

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
            self.say(tr("Looking for downloads that are not in your Library..."))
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
            self.say(tr("All the downloads VDL can find are already in your Library"))
        elif action == "retry-later":        # (not marked done: tried again next time)
            self.say(tr("VDL couldn't look through its download folder - please try again"))

    def _explain_no_access(self, result, foreign):
        n = len(result.unreadable)
        what = (tr("{n} file{s} in Download/VDL", n=n, s='s' if n != 1 else '') if n
                else tr("Files in Download/VDL"))
        self._sheet(tr("Some downloads can't be added"), [(tr("OK"), lambda: None, "primary")],
                    note=tr("{what} can't be opened by VDL - they were probably saved by an earlier "
                            "installation of VDL, and Android only lets an app open its own files. "
                            "Your files are safe. To watch them, open your phone's Files app and go to "
                            "Download > VDL.", what=what) if core.IS_ANDROID else
                         tr("{what} can't be opened by VDL (no permission). Your files are safe.",
                            what=what.replace('Download/VDL', 'your download folder')))

    def _offer_older(self, found, cannot_read):
        where = "Download/VDL" if core.IS_ANDROID else self.folder
        note = tr("VDL found {summary} in {where} that {verb} not in your Library. Add them? Files stay "
                  "where they are and are not changed. If you removed some of these from the Library "
                  "with an older VDL, it can't tell - check the list first.",
                  summary=vdl_legacy.summary(found), where=where, verb='is' if len(found) == 1 else 'are')
        if cannot_read:
            note += tr(" (Some other files there can't be opened by VDL - see Settings > Find older downloads.)")
        self._sheet(tr("Downloads not in your Library"), [
            (tr("Add to Library"), lambda: self._import_older(found), "primary"),
            (tr("See the list"), lambda: self._older_list(found), "ghost"),
            (tr("No thanks"), self._decline_older, "ghost")], note=note)

    def _older_list(self, found):
        shown = found[:60]
        rows = [(f"{e['title']}  -  {core.human_size(e['size'])}" if e["size"] else e["title"], None, "")
                for e in shown]
        if len(found) > len(shown):
            rows.append((tr("... and {n} more", n=len(found) - len(shown)), None, ""))
        rows += [(tr("Add to Library"), lambda: self._import_older(found), "primary"),
                 (tr("No thanks"), self._decline_older, "ghost")]
        self._sheet(tr("{n} downloads not in your Library", n=len(found)), rows)

    def _import_older(self, found):
        try:
            added = self.history.import_legacy(found)
        except Exception as e:
            print("VDL: could not add older downloads:", e)
            self.say(tr("Could not add the downloads - please try again"))
            return
        self._set_legacy("done")
        self.say(tr("Added {added} download{s} to your Library", added=added, s='s' if added != 1 else ''))
        self._search_now()

    def _decline_older(self):
        self._set_legacy("declined")
        self.say(tr("OK - you can add them later in Settings"))

    def _set_legacy(self, value):
        self.legacy_import = value
        self.save_settings()
