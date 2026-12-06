"""
vdl_ctl_subtitles.py - subtitles on Root: the subtitle settings, fetching
subtitles for a download (also right after it finishes), the subtitle chip
on Collect previews, and a download's subtitle menu (add from the source,
pick a file, remove).

v2.9.0 (WP4): moved unchanged from Root in main.py, with the three subtitle
setting tables (SUB_MODE_LABELS, SUB_MODE_KEYS, SUB_LANG_CHOICES), which
main.py imports back. SubtitlesMixin is a plain mixin of Root: the methods
run with the same `self` (the Root widget) as before; it has no state, no
__init__ and no Kivy properties of its own. The subtitle logic itself is
unchanged in vdl_subtitles.py.
"""

import os

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.modalview import ModalView
from kivy.utils import get_color_from_hex as hexc

import vdl_core as core
import vdl_files
import vdl_subtitles as subs
import vdl_ui as ui
from vdl_i18n import tr

SUB_MODE_LABELS = {"ask": "Ask me", "auto": "Automatic", "never": "Never"}
SUB_MODE_KEYS = {v: k for k, v in SUB_MODE_LABELS.items()}
SUB_LANG_CHOICES = {"English, then Swahili": ["en", "sw"], "Swahili, then English": ["sw", "en"],
                    "English only": ["en"], "Swahili only": ["sw"]}


class SubtitlesMixin:
    """Root's subtitle settings, chips and menus (moved unchanged from main.py)."""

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
                self._say_soon(tr("Subtitles: {problem}", problem=problem))
            elif saved:
                self._say_soon(tr("Subtitles added: ") + ", ".join(subs.label(x["language"], x["kind"])
                                                              for x in saved))
            else:
                self._say_soon(tr("No subtitles in your languages for this video"))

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
            return tr("Subtitles: off")
        names = [subs.label(subs.base_language(c), k, translated=bool(t)).replace(" (from None)", "")
                 for c, k, t in chosen]
        return tr("CC: ") + ", ".join(n.replace(" (subtitles)", "") for n in names)

    def collect_subtitle_chip(self, key, row):
        item = self.collect_items.get(key)
        if item is None or self.collector is None:
            return
        meta = item.get("meta") or {}
        from kivy.uix.dropdown import DropDown
        dropdown = DropDown(auto_width=False, width=dp(260))
        chosen = self._subtitle_choice(meta)
        for text, pick in [(tr("No subtitles"), None)] + self._subtitle_options(meta):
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
        buttons = [((tr("Delete  {label}", label=s['label']) if s["vdl_file"]
                     else tr("Hide  {label}", label=s['label'])),
                    lambda s=s: self._remove_subtitle(entry, s, ids), "ghost") for s in have]
        url = entry.get("url") or ""
        if self.subtitle_fetcher is not None and url.startswith(("http://", "https://")):
            buttons.append((tr("Get from the source"), lambda: self._subtitles_from_source(key), "primary"))
        buttons.append((tr("Pick a subtitle file"), lambda: self.pick_subtitle_file(key), "ghost"))
        note = (tr("No subtitles yet.") if not have else
                tr("Subtitles marked \"automatic captions\" or \"machine-translated\" are made by a computer "
                   "and can contain mistakes."))
        self._sheet(tr("Subtitles"), buttons, note=note)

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
                self.say(tr("Could not remove the subtitle - please try again"))
                return
            self.say(tr("Subtitle deleted") if own else tr("Subtitle hidden - your file is kept"))
            self._sidecars, self._hidden_subs = {}, None
            self._search_now()
        if own:
            self._confirm(tr("Delete {label}?", label=sub['label']),
                          tr("VDL saved this subtitle file next to the video, "
                             "so it is deleted. The video is not touched."), tr("Delete"), remove)
        else:
            self._confirm(tr("Hide {label}?", label=sub['label']),
                          tr("This subtitle file was put next to the video by you "
                             "or another app. VDL stops offering it, but the file itself is kept."),
                          tr("Hide"), remove)

    def _subtitles_from_source(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict):
            return
        options = self._subtitle_options(entry.get("meta") or {})
        if not options:                       # not read yet: your languages, by your settings
            self.request_subtitles(entry["id"], None, asked=True)
            self.say(tr("Looking for subtitles in your languages..."))
            return
        buttons = [(text, lambda p=pick: (self.request_subtitles(entry["id"], [p], asked=True),
                                          self.say(tr("Getting subtitles..."))), "ghost")
                   for text, pick in options]
        self._sheet(tr("Get subtitles"), buttons)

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
        cancel, ok = ui.FlatButton(text=tr("Cancel")), ui.FlatButton(text=tr("Use this file"))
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
        buttons.append((tr("Not sure"), lambda: self._attach_subtitle_file(entry, path, None), "ghost"))
        self._sheet(tr("Which language is this subtitle?"), buttons, note=name or "",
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
            self.say(tr("Could not add the subtitle file"))
            return
        finally:
            vdl_files.discard_picked(path)        # VDL's temporary copy of the picked file (Android)
        self.say(tr("Subtitle added: ") + subs.label(language, "file"))
        self._sidecars = {}
        self._search_now()
