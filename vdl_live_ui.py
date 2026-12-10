"""
vdl_live_ui.py - the Live TV destination (v3.1): Discover, Following, Latest and
My Sources, channel details and the hand-over to the live player.

Self-contained: its own state lives here (LiveView), not on Root, so Live TV
stays separate from downloads, the Library and the Plan. Root only shows the
screen and calls LiveView.refresh() when the tab opens. Each thing has its own
place: the lists here, a channel in its sheet, playback in the player screen.

Channels come from vdl_live (VDL's catalogue: owner-approved, class "A", never
YouTube) and from the user's own sources (vdl_sources / vdl_live_store, which
also keeps Following and recently watched). Programme information comes only
from real guides (vdl_epg); without one, nothing is shown - never made up.
The guide has its own page, apart from the lists and from the player.
"""

import os
import threading
import time

from kivy.app import App
from kivy.clock import Clock, mainthread
from kivy.lang import Builder
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, ObjectProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.metrics import dp
from kivy.uix.modalview import ModalView

import vdl_live
import vdl_ui as ui
from vdl_i18n import tr

PAGES = ("discover", "following", "latest", "sources", "source", "guide")
TABS = {"discover": "discover", "following": "following", "latest": "latest",
        "sources": "sources", "source": "sources"}           # the guide keeps the tab it came from
GUIDE_CHECK = 3600              # look for guides that are due at most this often
SHOW_ROWS = 300                 # rows drawn at once (a search finds the rest of a big playlist)


def user_region():
    """The user's country (two letters) from the phone / computer settings, or ''."""
    try:
        import vdl_core
        if vdl_core.IS_ANDROID:
            from jnius import autoclass
            return (autoclass("java.util.Locale").getDefault().getCountry() or "").upper()
        import locale
        loc = locale.getlocale()[0] or ""
        return loc.split("_")[1][:2].upper() if "_" in loc else ""
    except Exception:
        return ""


def channel_sub(channel):
    """'TZ · Swahili, English · News' - what a row says under the name."""
    parts = [channel.country, ", ".join(channel.languages[:2]), ", ".join(channel.categories[:2])]
    if channel.mine:
        parts.append(channel.source_name)
    return "  ·  ".join(p for p in parts if p)


def when(ts, now=None):
    """'today' / 'yesterday' / '3 days ago' for a source's last update."""
    if not ts:
        return ""
    days = int(((now or time.time()) - ts) // 86400)
    if days <= 0:
        return tr("updated today")
    if days == 1:
        return tr("updated yesterday")
    return tr("updated {days} days ago", days=days)


def clock(ts, now=None):
    """'19:00', or 'Tue 19:00' when not today (this device's time zone)."""
    t, today = time.localtime(ts), time.localtime(now or time.time())
    hm = time.strftime("%H:%M", t)
    return hm if t[:3] == today[:3] else time.strftime("%a ", t) + hm


def programme_line(p, now=None):
    """'19:00 - 20:00' for a programme."""
    return f"{clock(p['start'], now)} - {time.strftime('%H:%M', time.localtime(p['stop']))}"


class LiveTab(ButtonBehavior, Label):
    """Discover / Following / Latest / My Sources switch at the top of Live TV."""
    active = BooleanProperty(False)


class ChannelRow(ButtonBehavior, BoxLayout):
    channel_id = StringProperty("")
    name = StringProperty("")
    sub = StringProperty("")
    logo = StringProperty("")
    following = BooleanProperty(False)
    view = ObjectProperty(None, allownone=True)

    def on_release(self):
        if self.view:
            self.view.open_channel(self.channel_id)


class SourceRow(ButtonBehavior, BoxLayout):
    source_id = NumericProperty(0)
    name = StringProperty("")
    sub = StringProperty("")
    problem = BooleanProperty(False)
    view = ObjectProperty(None, allownone=True)

    def on_release(self):
        if self.view:
            self.view.open_source(self.source_id)


class ChannelSheet(ModalView):
    """A channel's details: Watch live, Follow, and what it is."""
    view = ObjectProperty(None, allownone=True)
    channel_id = StringProperty("")
    name = StringProperty("")
    sub = StringProperty("")
    description = StringProperty("")
    logo = StringProperty("")
    following = BooleanProperty(False)
    note = StringProperty("")             # e.g. only plays in some countries
    can_watch = BooleanProperty(True)
    now_text = StringProperty("")         # from the channel's guide only; '' when unknown
    next_text = StringProperty("")
    has_guide = BooleanProperty(False)
    problem = StringProperty("")          # why Watch live didn't start (wraps, unlike the status line)


class GuideRow(BoxLayout):
    """One programme on the guide page."""
    when = StringProperty("")
    title = StringProperty("")
    desc = StringProperty("")
    current = BooleanProperty(False)


class AddSourceSheet(ModalView):
    """Add a playlist or stream: an address, or a file."""
    view = ObjectProperty(None, allownone=True)
    problem = StringProperty("")
    busy = BooleanProperty(False)
    is_android = BooleanProperty(False)


class LiveView(BoxLayout):
    page = StringProperty("discover")
    query = StringProperty("")
    category = StringProperty("")
    categories = ListProperty([])
    message = StringProperty("")           # shown when a page has nothing to list
    source_id = NumericProperty(0)         # the source shown on the "source" page
    source_title = StringProperty("")
    source_can_refresh = BooleanProperty(False)
    busy = StringProperty("")              # e.g. "Updating..." on a source's page
    tab = StringProperty("discover")       # the tab shown as selected
    guide_channel = StringProperty("")     # the channel on the guide page
    guide_title = StringProperty("")
    guide_back = StringProperty("discover")

    def __init__(self, **kw):
        super().__init__(**kw)
        self.catalogue = None
        self.public = None              # Public channels (not authorized; shown apart)
        self._blocklist_running = False
        self.store = None
        self.guides = None
        self.region = ""
        self._guides_checked = 0
        self._guides_running = False
        self._starting = False
        self._search = Clock.create_trigger(lambda dt: self.show(), 0.25)

    # ----- data
    def _load(self):
        if self.catalogue is None:
            self.catalogue = vdl_live.load_bundled()
            for cid, reason in self.catalogue.refused:
                print(f"VDL: Live TV channel {cid} not listed: {reason}")
            self.region = user_region()
        if self.public is None:
            folder = getattr(App.get_running_app(), "user_data_dir", None)
            try:
                self.public = vdl_live.load_public(vdl_live.read_blocklist(folder) if folder else ())
            except Exception as e:
                print("VDL: Public channels not available:", repr(e))
                self.public = vdl_live.PublicChannels({})
            for cid, reason in self.public.refused:
                print(f"VDL: public channel {cid} not listed: {reason}")
            if folder and vdl_live.PUBLIC_CHANNELS_ON and vdl_live.blocklist_due(folder):
                self._update_blocklist(folder)
        if self.store is None:
            app = App.get_running_app()
            folder = getattr(app, "user_data_dir", None)
            if folder:
                try:
                    import vdl_live_store
                    self.store = vdl_live_store.LiveStore(folder)
                except Exception as e:
                    print("VDL: Live TV following/recent not available:", repr(e))
        if self.guides is None:
            folder = getattr(App.get_running_app(), "user_data_dir", None)
            if folder:
                try:
                    import vdl_epg
                    self.guides = vdl_epg.GuideStore(folder)
                except Exception as e:
                    print("VDL: Live TV guide not available:", repr(e))

    def _update_blocklist(self, folder):
        """Fetch iptv-org's blocklist in the background (weekly); drop newly blocked channels."""
        if self._blocklist_running:
            return
        self._blocklist_running = True

        def work():
            import vdl_sources
            blocked = None
            try:
                blocked = vdl_live.update_blocklist(
                    folder, lambda url: vdl_sources.fetch(url, limit=2 * 1024 * 1024))
            except Exception as e:
                print("VDL: public channels blocklist not updated:", repr(e))
            self._blocklist_done(blocked)
        threading.Thread(target=work, daemon=True).start()

    @mainthread
    def _blocklist_done(self, blocked):
        self._blocklist_running = False
        if blocked:
            self.public = vdl_live.load_public(blocked)
            self.show()

    def _following(self):
        return set(self.store.following()) if self.store else set()

    def _source_names(self):
        return {s["id"]: s["name"] for s in self.store.sources()} if self.store else {}

    def channel(self, cid, names=None):
        """A channel by id: VDL's catalogue or the user's own sources."""
        found = self.catalogue.get(cid) if self.catalogue else None
        if found is None and self.public is not None:
            found = self.public.get(cid)
        if found is None and self.store and cid.startswith("my:"):
            entry = self.store.my_channel(cid)
            if entry:
                names = names if names is not None else self._source_names()
                found = vdl_live.user_channel(entry, names.get(entry["source_id"], tr("My Sources")))
        return found

    # ----- pages
    def refresh(self):
        """Called by Root when the Live TV tab opens."""
        self._load()
        public = self.public.categories() if self.public is not None else []
        self.categories = list(dict.fromkeys(self.catalogue.categories() + public))
        if self.category not in self.categories:
            self.category = ""
        self.show()
        if time.time() - self._guides_checked >= GUIDE_CHECK:
            self.update_guides()

    def set_page(self, page):
        if page in PAGES:
            self.page = page
            self.tab = TABS.get(page, self.tab)
            self.show()

    def set_query(self, text):
        self.query = text
        self._search()

    def set_category(self, category):
        self.category = "" if category == self.category else category
        self.show()

    def show(self):
        if self.catalogue is None:
            return
        box = self.ids.live_box
        box.clear_widgets()
        following = self._following()
        names = self._source_names()
        if self.page == "discover":
            self._fill_chips()
            channels = self.catalogue.find(self.query, self.category)
            self._rows(box, channels, following)
            public = self.public.find(self.query, self.category) if self.public is not None else []
            if public:
                box.add_widget(self._section(tr("PUBLIC CHANNELS - NOT VERIFIED BY VDL")))
                self._rows(box, public[:SHOW_ROWS], following)
            if not len(self.catalogue) and not (self.public is not None and len(self.public)):
                self.message = tr("No channels yet.\n\nVDL only lists channels whose broadcasters allow "
                                  "them to be watched in VDL. They will appear here as permissions are "
                                  "confirmed - nothing to set up.")
            elif not channels and not public:
                self.message = tr("No channel matches. Try another word or category.")
            else:
                self.message = ""
        elif self.page == "following":
            ids = self.store.following() if self.store else []
            channels = [c for c in (self.channel(i, names) for i in ids) if c]
            self._rows(box, channels, following)
            self.message = "" if channels else tr("Channels you follow appear here.\n\nOpen a channel and "
                                                  "tap Follow.")
        elif self.page == "latest":
            recent = [c for c in (self.channel(i, names) for i in (self.store.recent() if self.store else []))
                      if c]
            seen = {c.id for c in recent}                  # each channel once on the page
            new = [c for c in self.catalogue.new_channels() if c.id not in seen]
            if recent:
                box.add_widget(self._section(tr("RECENTLY WATCHED")))
                self._rows(box, recent, following)
            if new:
                box.add_widget(self._section(tr("NEW IN VDL")))
                self._rows(box, new, following)
            self.message = "" if (recent or new) else tr("Channels you watched and channels new in VDL "
                                                         "appear here.")
        elif self.page == "sources":
            sources = self.store.sources() if self.store else []
            for src in sources:
                sub = tr("{n} channels", n=src["channels"]) if src["channels"] != 1 else tr("1 channel")
                sub += "  ·  " + (tr("added from a file") if not src["address"] else when(src["refreshed"]))
                if src["problem"]:
                    sub = src["problem"]
                box.add_widget(SourceRow(source_id=src["id"], name=src["name"], sub=sub,
                                         problem=bool(src["problem"]), view=self))
            self.message = "" if sources else tr("Add your own playlists (M3U / M3U8) or stream "
                                                 "addresses here.\n\nAdd only sources you have the "
                                                 "right to watch.")
        elif self.page == "guide":
            self._show_guide(box)
        else:                                              # one of the user's sources
            src = self.store.source(self.source_id) if self.store else None
            if src is None:
                self.set_page("sources")
                return
            self.source_title = src["name"]
            self.source_can_refresh = bool(src["address"])
            entries = self.store.source_channels(src["id"])
            channels = [vdl_live.user_channel(e, src["name"]) for e in entries]
            found = [c for c in channels if c.matches(self.query)]
            self._rows(box, found[:SHOW_ROWS], following)
            if src["problem"]:
                self.message = src["problem"]
            elif not found:
                self.message = tr("No channel matches.") if channels else tr("This source has no channels.")
            elif len(found) > SHOW_ROWS:
                self.message = ""
                box.add_widget(self._section(tr("{n} MORE - SEARCH TO FIND THEM", n=len(found) - SHOW_ROWS)))
            else:
                self.message = ""

    def _section(self, text):
        from kivy.factory import Factory
        return Factory.SectionLabel(text=text)          # VDL's section heading (vdl_ui.KV)

    def _rows(self, box, channels, following):
        for c in channels:
            box.add_widget(ChannelRow(channel_id=c.id, name=c.name, sub=channel_sub(c), logo=c.logo,
                                      following=c.id in following, view=self))

    def _fill_chips(self):
        chips = self.ids.live_chips
        chips.clear_widgets()
        for cat in ([""] + self.categories) if self.categories else []:
            active = cat == self.category
            chip = ui.FlatButton(text=cat or tr("All"), style="primary" if active else "ghost",
                                 font_size="13sp", size_hint=(None, 1))
            chip.texture_update()
            chip.width = chip.texture_size[0] + dp(28)
            chip.bind(on_release=lambda w, c=cat: self.set_category(c))
            chips.add_widget(chip)

    # ----- programme guide
    def guide_urls(self, channel):
        """The guides that may describe this channel: its own (catalogue) or its source's."""
        if channel.mine:
            src = self.store.source(channel.source_id) if self.store and channel.source_id else None
            return src["epg"] if src else []
        return [channel.guide_url] if channel.guide_url else []

    def schedule(self, channel, limit=40):
        if not self.guides or not channel.tvg_id:
            return []
        try:
            return self.guides.schedule(channel.tvg_id, self.guide_urls(channel), limit=limit)
        except Exception as e:
            print("VDL: reading the guide failed:", repr(e))
            return []

    def update_guides(self, only=None, force=False):
        """Read due guides in the background (never on Kivy's thread)."""
        if self._guides_running or not self.store or not self.guides:
            return
        self._guides_running, self._guides_checked = True, time.time()

        def work():
            import vdl_sources
            try:
                problems = vdl_sources.update_guides(self.store, self.guides, self.catalogue,
                                                     only=only, force=force)
                for url, problem in problems:
                    print(f"VDL: guide {url}: {problem}")
            except Exception as e:
                print("VDL: updating guides failed:", repr(e))
            finally:
                self._guides_done()
        threading.Thread(target=work, daemon=True).start()

    @mainthread
    def _guides_done(self):
        self._guides_running = False
        if self.page == "guide":
            self.show()

    def open_guide(self, cid, sheet=None):
        channel = self.channel(cid)
        if channel is None:
            return
        if sheet is not None:
            sheet.dismiss()
        self.guide_back = self.tab
        self.guide_channel, self.guide_title = cid, channel.name
        self.set_page("guide")

    def close_guide(self):
        self.set_page(self.guide_back if self.guide_back != "sources" or not self.source_id
                      else "source")

    def _show_guide(self, box):
        channel = self.channel(self.guide_channel)
        items = self.schedule(channel) if channel else []
        for p in items:
            box.add_widget(GuideRow(when=(tr("On now") + "  ·  " if p["now"] else "") + programme_line(p),
                                    title=p["title"], desc=p["desc"], current=p["now"]))
        if items:
            from urllib.parse import urlparse
            hosts = ", ".join(dict.fromkeys(urlparse(u).hostname or "" for u in self.guide_urls(channel)))
            box.add_widget(self._section(tr("TIMES IN THIS DEVICE'S TIME ZONE  ·  GUIDE: {hosts}",
                                            hosts=hosts.upper())))
            self.message = ""
        else:
            self.message = tr("No programme information for this channel right now.")

    # ----- a channel
    def open_channel(self, cid):
        channel = self.channel(cid)
        if channel is None:
            return
        plays = channel.plays_in(self.region)
        note = "" if plays else tr("The broadcaster allows this channel only in: {regions}",
                                   regions=", ".join(channel.regions))
        if channel.mine:
            note = tr("From your source \"{name}\".", name=channel.source_name)
        elif channel.public:
            note = tr("Public stream listed from the open iptv-org directory. Not verified by VDL: "
                      "the broadcaster has not confirmed it for VDL.")
        items = self.schedule(channel, limit=3)
        current = items[0] if items and items[0]["now"] else None
        upcoming = next((p for p in items if not p["now"]), None)
        sheet = ChannelSheet(view=self, channel_id=cid, name=channel.name, sub=channel_sub(channel),
                             description=channel.description, logo=channel.logo,
                             following=bool(self.store and self.store.is_following(cid)),
                             note=note, can_watch=plays, has_guide=bool(items),
                             now_text=(tr("Now") + "  " + programme_line(current) + "  " + current["title"])
                             if current else "",
                             next_text=(tr("Next") + "  " + clock(upcoming["start"]) + "  " + upcoming["title"])
                             if upcoming else "")
        sheet.open()
        return sheet

    def toggle_follow(self, sheet):
        if not self.store:
            return
        follow = not sheet.following
        self.store.set_following(sheet.channel_id, follow)
        sheet.following = follow
        self.show()

    def watch(self, sheet):
        sheet.problem = ""
        self.watch_channel(sheet.channel_id, on_started=sheet.dismiss, sheet=sheet)

    def watch_channel(self, cid, on_started=None, sheet=None):
        """Hand the channel to the live player. On a computer the stream is checked first
        (in the background), so a channel that can't play says why here."""
        channel = self.channel(cid)
        if channel is None or not channel.plays_in(self.region) or self._starting:
            return
        import vdl_core
        if vdl_core.IS_ANDROID:
            self._start(channel, "", on_started, sheet)
            return
        self._starting = True
        self._say(tr("Connecting to {name}...", name=channel.name))

        def work():
            import vdl_live_player
            try:
                problem = vdl_live_player.check_stream(channel.stream)
            except Exception as e:
                print("VDL: checking the stream failed:", repr(e))
                problem = ""
            self._start(channel, problem, on_started, sheet)
        threading.Thread(target=work, daemon=True).start()

    @mainthread
    def _start(self, channel, problem, on_started, sheet=None):
        self._starting = False
        if not problem:
            import vdl_live_player
            ok, problem = vdl_live_player.play(channel)
        if problem:
            if sheet is not None and sheet.parent:
                sheet.problem = problem                    # shown in the sheet, in full
                root = ui.app_root()
                if root and getattr(root, "message", "").startswith(tr("Connecting to {name}...",
                                                                         name=channel.name)):
                    root.say("", 0)
            else:
                self._say(problem)
            return
        if self.store:
            self.store.watched(channel.id)
        if on_started:
            on_started()
        if self.page == "latest":
            self.show()

    def _say(self, text):
        root = ui.app_root()
        if root:
            root.say(text, 8)

    # ----- My Sources
    def open_source(self, sid):
        self.source_id = int(sid)
        self.ids.live_search.text = ""
        self.query = ""
        self.set_page("source")

    def add_source_sheet(self):
        import vdl_core
        sheet = AddSourceSheet(view=self, is_android=vdl_core.IS_ANDROID)
        sheet.open()
        return sheet

    def add_from_sheet(self, sheet):
        address = sheet.ids.source_address.text.strip()
        name = sheet.ids.source_name.text.strip()
        if not address:
            sheet.problem = tr("Type or paste the playlist's or stream's address.")
            return
        is_file = "://" not in address and os.path.isfile(os.path.expanduser(address))
        if is_file:
            address = os.path.expanduser(address)
        self._add(sheet, address, name, is_file)

    def choose_file(self, sheet):
        def picked(path, display_name=None, problem=None):
            if problem:
                sheet.problem = problem
            elif path:
                name = sheet.ids.source_name.text.strip() or os.path.splitext(display_name or "")[0]
                self._add(sheet, path, name, True, picked_copy=True)
        import vdl_core
        if vdl_core.IS_ANDROID:
            import vdl_files
            import vdl_m3u
            vdl_files.pick_file(picked, "*/*", limit=vdl_m3u.MAX_BYTES,
                                too_large=tr("This playlist is too large (more than 8 MB)."))
            return
        @mainthread
        def chosen(path):
            if path:
                picked(path, os.path.basename(path))
            elif path is None:
                sheet.problem = tr("Type the playlist file's location (for example "
                                   "~/Downloads/channels.m3u) in the address box.")
        # (the computer's file dialog waits for the user: never on Kivy's thread)
        threading.Thread(target=lambda: chosen(desktop_pick_file()), daemon=True).start()

    def _add(self, sheet, address, name, is_file, picked_copy=False):
        if sheet.busy or not self.store:
            return
        sheet.busy, sheet.problem = True, ""

        def work():
            import vdl_sources
            try:
                sid, playlist = vdl_sources.add(self.store, address, name, is_file=is_file)
                self._added(sheet, sid, playlist, "")
                if playlist["epg"]:
                    self._later(lambda: self.update_guides(only=playlist["epg"], force=True))
            except vdl_sources.PlaylistError as e:
                self._added(sheet, None, None, str(e))
            except Exception as e:
                print("VDL: adding a source failed:", repr(e))
                self._added(sheet, None, None, tr("VDL couldn't add this source."))
            finally:
                if picked_copy:
                    import vdl_files
                    vdl_files.discard_picked(address)
        threading.Thread(target=work, daemon=True).start()

    @mainthread
    def _added(self, sheet, sid, playlist, problem):
        sheet.busy = False
        if problem:
            sheet.problem = problem
            return
        sheet.dismiss()
        skipped = len(playlist["skipped"])
        n = len(playlist["channels"])
        added = tr("Added {n} channels", n=n) if n != 1 else tr("Added 1 channel")
        self._say(added + (tr(" ({skipped} could not be used)", skipped=skipped) if skipped else ""))
        self.open_source(sid)

    def refresh_source(self):
        if self.busy or not self.store:
            return
        sid = self.source_id
        self.busy = tr("Updating...")

        def work():
            import vdl_sources
            try:
                playlist = vdl_sources.refresh(self.store, sid)
                self._refreshed("")
                if playlist["epg"]:
                    self._later(lambda: self.update_guides(only=playlist["epg"], force=True))
            except vdl_sources.PlaylistError as e:
                self._refreshed(str(e))
            except Exception as e:
                print("VDL: updating a source failed:", repr(e))
                self._refreshed(tr("VDL couldn't update this source."))
        threading.Thread(target=work, daemon=True).start()

    @mainthread
    def _later(self, fn):
        fn()

    @mainthread
    def _refreshed(self, problem):
        self.busy = ""
        self._say(problem or tr("Source updated"))
        self.show()

    def remove_source(self):
        root = ui.app_root()
        sid, name = self.source_id, self.source_title

        def remove():
            if self.store:
                self.store.remove_source(sid)
                if self.guides:
                    import vdl_sources
                    try:
                        self.guides.keep_only(vdl_sources.guide_wanted(self.store, self.catalogue))
                    except Exception as e:
                        print("VDL: tidying guides failed:", repr(e))
            self.source_id = 0
            self.set_page("sources")
            self._say(tr("Removed \"{name}\"", name=name))
        if root is None:
            remove()
            return
        root._sheet(tr("Remove \"{name}\"?", name=name),
                    [(tr("Remove"), remove, "primary"), (tr("Cancel"), lambda: None, "ghost")],
                    note=tr("Its channels also leave Following and Latest. You can add it again later."))

    def close(self):
        if self.store:
            self.store.close()
            self.store = None
        if self.guides:
            self.guides.close()
            self.guides = None


def desktop_pick_file():
    """A playlist file chosen in the computer's own file dialog (zenity / kdialog).
    Returns the path, "" when cancelled, None when there is no such dialog."""
    import shutil
    import subprocess
    for program, args in (("zenity", ["--file-selection", "--title=Choose a playlist",
                                      "--file-filter=Playlists | *.m3u *.m3u8 *.M3U *.M3U8",
                                      "--file-filter=All files | *"]),
                          ("kdialog", ["--getopenfilename", os.path.expanduser("~"),
                                       "*.m3u *.m3u8|Playlists"])):
        path = shutil.which(program)
        if path:
            try:
                out = subprocess.run([path] + args, capture_output=True, text=True, timeout=600)
            except (OSError, subprocess.TimeoutExpired):
                return None
            return out.stdout.strip() if out.returncode == 0 else ""
    return None


KV = """
#:import tr vdl_i18n.tr
#:import hexc kivy.utils.get_color_from_hex
#:import ui vdl_ui

<LiveTab>:
    font_size: '14sp'
    bold: self.active
    color: hexc(ui.WHITE) if self.active else hexc(ui.SILVER_DIM)
    size_hint_x: None
    width: self.texture_size[0] + dp(24)
    canvas.after:
        Color:
            rgba: hexc(ui.SILVER) if self.active else (0, 0, 0, 0)
        Rectangle:
            pos: self.x + dp(12), self.y + dp(4)
            size: self.width - dp(24), dp(2)

<ChannelRow>:
    orientation: 'horizontal'
    size_hint_y: None
    height: dp(76)
    padding: dp(10), dp(10)
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if self.state == 'down' else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    FloatLayout:
        size_hint: None, None
        size: dp(64), dp(48)
        pos_hint: {'center_y': 0.5}
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(8)]
        LineIcon:
            kind: 'live'
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(22), dp(22)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.logo else 1
        AsyncImage:
            source: root.logo
            fit_mode: 'contain'
            pos_hint: {'x': 0, 'y': 0}
            opacity: 1 if root.logo else 0
    BoxLayout:
        orientation: 'vertical'
        padding: 0, dp(4)
        Label:
            text: root.name
            bold: True
            font_size: '15sp'
            color: hexc(ui.WHITE)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
        Label:
            text: root.sub
            font_size: '12sp'
            color: hexc(ui.MUTED)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
    Label:
        text: tr('Following') if root.following else ''
        font_size: '11sp'
        color: hexc(ui.SILVER)
        size_hint_x: None
        width: self.texture_size[0] + dp(6) if root.following else 0

<SourceRow>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(72)
    padding: dp(16), dp(14)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if self.state == 'down' else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    Label:
        text: root.name
        bold: True
        font_size: '15sp'
        color: hexc(ui.WHITE)
        text_size: self.size
        shorten: True
        shorten_from: 'right'
        halign: 'left'
        valign: 'middle'
    Label:
        text: root.sub
        font_size: '12sp'
        color: hexc(ui.RED) if root.problem else hexc(ui.MUTED)
        text_size: self.size
        shorten: True
        shorten_from: 'right'
        halign: 'left'
        valign: 'middle'

<AddSourceSheet>:
    size_hint: (None, None)
    width: min(dp(520), self.parent.width - dp(24)) if self.parent else dp(360)
    height: add_box.minimum_height
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: 0, 0, 0, 0.6
    BoxLayout:
        id: add_box
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        padding: dp(20), dp(18), dp(20), dp(18)
        spacing: dp(10)
        canvas.before:
            Color:
                rgba: hexc(ui.SURFACE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(18)]
        Label:
            text: tr('Add a source')
            bold: True
            font_size: '18sp'
            color: hexc(ui.WHITE)
            size_hint_y: None
            height: dp(30)
            text_size: self.size
            halign: 'left'
            valign: 'middle'
        TextInput:
            id: source_address
            hint_text: tr('Playlist or stream address (https://...)') if root.is_android else tr('Playlist or stream address, or a playlist file')
            multiline: False
            size_hint_y: None
            height: dp(44)
            font_size: '14sp'
            padding: dp(12), dp(11)
            background_normal: ''
            background_active: ''
            background_color: hexc(ui.SURFACE2)
            foreground_color: hexc(ui.WHITE)
            hint_text_color: hexc(ui.SILVER_DIM)
            cursor_color: hexc(ui.SILVER)
            disabled: root.busy
        TextInput:
            id: source_name
            hint_text: tr('Name (optional)')
            multiline: False
            size_hint_y: None
            height: dp(44)
            font_size: '14sp'
            padding: dp(12), dp(11)
            background_normal: ''
            background_active: ''
            background_color: hexc(ui.SURFACE2)
            foreground_color: hexc(ui.WHITE)
            hint_text_color: hexc(ui.SILVER_DIM)
            cursor_color: hexc(ui.SILVER)
            disabled: root.busy
        Label:
            text: root.problem if root.problem else (tr('Reading...') if root.busy else tr('Add only sources you have the right to watch. They stay on this device.'))
            font_size: '12sp'
            color: hexc(ui.RED) if root.problem else hexc(ui.SILVER_DIM)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1]
            halign: 'left'
        BoxLayout:
            size_hint_y: None
            height: dp(46)
            spacing: dp(10)
            FlatButton:
                text: tr('Add')
                style: 'primary'
                disabled: root.busy
                on_release: root.view.add_from_sheet(root)
            FlatButton:
                text: tr('Choose a file')
                style: 'ghost'
                disabled: root.busy
                on_release: root.view.choose_file(root)
            FlatButton:
                text: tr('Cancel')
                style: 'ghost'
                size_hint_x: None
                width: dp(96)
                on_release: root.dismiss()

<ChannelSheet>:
    size_hint: (None, None)
    width: min(dp(520), self.parent.width - dp(24)) if self.parent else dp(360)
    height: sheet_box.minimum_height
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: 0, 0, 0, 0.6
    BoxLayout:
        id: sheet_box
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        padding: dp(20), dp(18), dp(20), dp(18)
        spacing: 0                                   # (hidden rows take no room; gaps are in the rows)
        canvas.before:
            Color:
                rgba: hexc(ui.SURFACE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(18)]
        BoxLayout:
            size_hint_y: None
            height: dp(56)
            spacing: dp(14)
            FloatLayout:
                size_hint: None, None
                size: dp(72), dp(54)
                canvas.before:
                    Color:
                        rgba: hexc(ui.LINE)
                    RoundedRectangle:
                        pos: self.pos
                        size: self.size
                        radius: [dp(8)]
                LineIcon:
                    kind: 'live'
                    tint: hexc(ui.SILVER_DIM)
                    size_hint: None, None
                    size: dp(24), dp(24)
                    pos_hint: {'center_x': 0.5, 'center_y': 0.5}
                    opacity: 0 if root.logo else 1
                AsyncImage:
                    source: root.logo
                    fit_mode: 'contain'
                    pos_hint: {'x': 0, 'y': 0}
                    opacity: 1 if root.logo else 0
            BoxLayout:
                orientation: 'vertical'
                Label:
                    text: root.name
                    bold: True
                    font_size: '18sp'
                    color: hexc(ui.WHITE)
                    text_size: self.size
                    shorten: True
                    shorten_from: 'right'
                    halign: 'left'
                    valign: 'middle'
                Label:
                    text: root.sub
                    font_size: '12sp'
                    color: hexc(ui.MUTED)
                    text_size: self.size
                    shorten: True
                    shorten_from: 'right'
                    halign: 'left'
                    valign: 'middle'
        Label:
            text: root.description
            font_size: '13sp'
            color: hexc(ui.SILVER)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] + dp(12) if root.description else 0
            valign: 'bottom'
            halign: 'left'
        Label:
            text: root.now_text
            font_size: '13sp'
            bold: True
            color: hexc(ui.WHITE)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] + dp(12) if root.now_text else 0
            valign: 'bottom'
            opacity: 1 if root.now_text else 0
            shorten: True
            shorten_from: 'right'
            max_lines: 1
            halign: 'left'
        Label:
            text: root.next_text
            font_size: '12sp'
            color: hexc(ui.MUTED)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] + dp(6) if root.next_text else 0
            valign: 'bottom'
            opacity: 1 if root.next_text else 0
            shorten: True
            shorten_from: 'right'
            max_lines: 1
            halign: 'left'
        BoxLayout:
            size_hint_y: None
            height: dp(50) if root.has_guide else 0
            opacity: 1 if root.has_guide else 0
            disabled: not root.has_guide
            padding: 0, dp(10), 0, 0
            FlatButton:
                text: tr('Guide')
                style: 'ghost'
                font_size: '13sp'
                size_hint_x: None
                width: dp(120)
                on_release: root.view.open_guide(root.channel_id, root)
            Widget:
        Label:
            text: root.note
            font_size: '12sp'
            color: hexc(ui.SILVER_DIM)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] + dp(12) if root.note else 0
            valign: 'bottom'
            halign: 'left'
        Label:
            text: root.problem
            font_size: '13sp'
            color: hexc(ui.RED)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] + dp(12) if root.problem else 0
            opacity: 1 if root.problem else 0
            valign: 'bottom'
            halign: 'left'
        BoxLayout:
            size_hint_y: None
            height: dp(60)
            spacing: dp(10)
            padding: 0, dp(14), 0, 0
            FlatButton:
                text: tr('Watch live')
                style: 'primary' if root.can_watch else 'ghost'
                disabled: not root.can_watch
                on_release: root.view.watch(root)
            FlatButton:
                text: tr('Following') if root.following else tr('Follow')
                style: 'ghost'
                size_hint_x: None
                width: dp(130)
                on_release: root.view.toggle_follow(root)

<GuideRow>:
    orientation: 'vertical'
    size_hint_y: None
    height: dp(64) + (guide_desc.height if root.desc else 0)
    padding: dp(16), dp(12)
    spacing: dp(2)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if root.current else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(3)
            size: self.width, self.height - dp(6)
            radius: [dp(12)]
    Label:
        text: root.when
        font_size: '12sp'
        bold: root.current
        color: hexc(ui.SILVER) if root.current else hexc(ui.MUTED)
        size_hint_y: None
        height: dp(18)
        text_size: self.size
        halign: 'left'
        valign: 'middle'
    Label:
        text: root.title
        bold: True
        font_size: '15sp'
        color: hexc(ui.WHITE)
        size_hint_y: None
        height: dp(22)
        text_size: self.size
        shorten: True
        shorten_from: 'right'
        halign: 'left'
        valign: 'middle'
    Label:
        id: guide_desc
        text: root.desc
        font_size: '12sp'
        color: hexc(ui.MUTED)
        text_size: self.width, None
        size_hint_y: None
        height: min(self.texture_size[1], dp(48)) if root.desc else 0
        max_lines: 3
        shorten: True
        shorten_from: 'right'
        halign: 'left'

<LiveView>:
    orientation: 'vertical'
    padding: (max(dp(12), (self.width - dp(820)) / 2) if self.width > dp(900) else dp(12)), 0, (max(dp(12), (self.width - dp(820)) / 2) if self.width > dp(900) else dp(12)), dp(4)
    spacing: dp(6)
    BoxLayout:
        size_hint_y: None
        height: dp(40)
        LiveTab:
            text: tr('Discover')
            active: root.tab == 'discover'
            on_release: root.set_page('discover')
        LiveTab:
            text: tr('Following')
            active: root.tab == 'following'
            on_release: root.set_page('following')
        LiveTab:
            text: tr('Latest')
            active: root.tab == 'latest'
            on_release: root.set_page('latest')
        LiveTab:
            text: tr('My Sources')
            active: root.tab == 'sources'
            on_release: root.set_page('sources')
        Widget:
    TextInput:
        id: live_search
        hint_text: tr('Search channels')
        multiline: False
        size_hint_y: None
        height: dp(44) if root.page in ('discover', 'source') else 0
        opacity: 1 if root.page in ('discover', 'source') else 0
        disabled: root.page not in ('discover', 'source')
        font_size: '15sp'
        padding: dp(14), dp(11)
        background_normal: ''
        background_active: ''
        background_color: hexc(ui.SURFACE)
        foreground_color: hexc(ui.WHITE)
        hint_text_color: hexc(ui.SILVER_DIM)
        cursor_color: hexc(ui.SILVER)
        on_text: root.set_query(self.text)
    BoxLayout:
        size_hint_y: None
        height: dp(46) if root.page == 'sources' else 0
        opacity: 1 if root.page == 'sources' else 0
        disabled: root.page != 'sources'
        FlatButton:
            text: tr('Add a source')
            style: 'primary'
            size_hint_x: None
            width: dp(180)
            on_release: root.add_source_sheet()
        Widget:
    BoxLayout:
        size_hint_y: None
        height: dp(46) if root.page == 'source' else 0
        opacity: 1 if root.page == 'source' else 0
        disabled: root.page != 'source'
        spacing: dp(8)
        IconButton:
            kind: 'back'
            tint: hexc(ui.SILVER)
            size_hint_x: None
            width: dp(40)
            on_release: root.set_page('sources')
        Label:
            text: root.busy or root.source_title
            bold: True
            font_size: '16sp'
            color: hexc(ui.WHITE)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
        FlatButton:
            text: tr('Update')
            style: 'ghost'
            size_hint_x: None
            width: dp(96) if root.source_can_refresh else 0
            opacity: 1 if root.source_can_refresh else 0
            disabled: not root.source_can_refresh or bool(root.busy)
            on_release: root.refresh_source()
        FlatButton:
            text: tr('Remove')
            style: 'ghost'
            size_hint_x: None
            width: dp(96)
            on_release: root.remove_source()
    BoxLayout:
        size_hint_y: None
        height: dp(46) if root.page == 'guide' else 0
        opacity: 1 if root.page == 'guide' else 0
        disabled: root.page != 'guide'
        spacing: dp(8)
        IconButton:
            kind: 'back'
            tint: hexc(ui.SILVER)
            size_hint_x: None
            width: dp(40)
            on_release: root.close_guide()
        Label:
            text: root.guide_title
            bold: True
            font_size: '16sp'
            color: hexc(ui.WHITE)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
        FlatButton:
            text: tr('Watch live')
            style: 'primary'
            size_hint_x: None
            width: dp(120)
            on_release: root.watch_channel(root.guide_channel)
    ScrollView:
        size_hint_y: None
        height: dp(36) if (root.page == 'discover' and root.categories) else 0
        opacity: 1 if (root.page == 'discover' and root.categories) else 0
        do_scroll_y: False
        bar_width: 0
        BoxLayout:
            id: live_chips
            size_hint_x: None
            width: self.minimum_width
            spacing: dp(8)
    FloatLayout:
        ScrollView:
            pos_hint: {'x': 0, 'y': 0}
            do_scroll_x: False
            bar_width: dp(3)
            bar_color: hexc(ui.SILVER_DIM)
            scroll_type: ['bars', 'content']
            BoxLayout:
                id: live_box
                orientation: 'vertical'
                size_hint_y: None
                height: self.minimum_height
                spacing: dp(2)
                padding: 0, dp(4), 0, dp(16)
        Label:
            text: root.message
            font_size: '14sp'
            color: hexc(ui.MUTED)
            text_size: min(self.width - dp(32), dp(420)), None
            halign: 'center'
            valign: 'top'
            size_hint: 1, None
            height: self.texture_size[1]
            pos_hint: {'center_x': 0.5, 'top': 0.9}
            opacity: 1 if root.message else 0
"""

Builder.load_string(KV, filename="vdl_live_ui.kv")
