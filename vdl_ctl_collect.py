"""
vdl_ctl_collect.py - the Collect screen on Root: links waiting for a
preview, their preview cards and chips (quality, kind), and starting them
(one, or Get all).

v2.9.0 (WP4): moved unchanged from Root in main.py, with QUALITY_LABELS,
which main.py imports back. CollectMixin is a plain mixin of Root: the
methods run with the same `self` (the Root widget) as before; it has no
state, no __init__ and no Kivy properties of its own. The Collect logic
itself is unchanged in vdl_collect.py.
"""

from kivy.metrics import dp
from kivy.utils import get_color_from_hex as hexc

import vdl_core as core
import vdl_files
import vdl_ui as ui
from vdl_i18n import tr

QUALITY_LABELS = {v[0]: k for k, v in core.QUALITIES.items()}


class CollectMixin:
    """Root's Collect screen (moved unchanged from main.py)."""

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
            self.say(tr("That doesn't look like a link (http://, https:// or magnet:)"))
            return False
        if self.collector is None:
            self.say(tr("Preview isn't available in this window - downloading instead"))
            return self.add_links(text)
        added, existing = self.collector.add(urls, quality=QUALITY_LABELS.get(self.quality_label, "best"))
        if not added and self._plan_has_links(urls):     # (v3.0 Phase 2) kept for later, not in Collect
            self.say(tr("Already in your Plan (Up next)"))
            self.show_tab("plan")
            return True
        self.say(tr("Reading {added} link{s}...", added=added, s='s' if added != 1 else '') if added
                 else tr("Already in Collect")
                 + (tr(" ({existing} already in Collect)", existing=existing) if added and existing else ""))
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
                sub = tr("Reading link...")
            elif meta.get("error"):
                sub, sub_color, chip = (tr("Couldn't read it: {error}", error=meta['error']), ui.RED,
                                        tr("Try again"))
            elif meta.get("duplicate"):
                sub, chip, chip_style = tr("Already in your Library"), tr("Open"), "primary"
                a1, s1 = "Get again", "ghost"
            elif item.get("kind") == "torrent":
                sub = sub or tr("Torrent")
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
        self.collect_summary = (tr("{n} collected", n=n)
                                + (tr("  -  about {size}", size=core.human_size(total)) if sized else "")
                                if n else "")

    def collect_action(self, key, action):
        item = self.collect_items.get(key)
        if item is None or self.collector is None:
            return
        if action in ("Get", "Get again"):
            self._collect_start([item])
            self.say(tr("Started: {title}", title=item.get('title') or item['url']))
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
            self.say(tr("Nothing to start - these are already in your Library or couldn't be read"))
            return
        self._collect_start(start)
        self.say(tr("Started {n} download{s}", n=len(start), s='s' if len(start) != 1 else '')
                 + (tr(" - {held} left in Collect (already downloaded or unreadable)", held=held) if held else ""))
        self.show_tab("activity")

    def collect_clear(self):
        if self.collector is not None:
            self.collector.remove(*[i["id"] for i in self.collector.items()])

    def _collect_start(self, items):
        self._submit(items)
        self._mark_collect_dirty()
