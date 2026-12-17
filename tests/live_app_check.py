"""
v3.1: drive the REAL VDL desktop app through Live TV and write what the user
would see as JSON: python tests/live_app_check.py OUT.json [SHOTS_DIR] [--empty | --public]

Run by tests/test_live_ui.py in a fresh HOME (never the user's own data).
The channels are MADE UP for the test (example.org addresses, nothing is
played or fetched) and replace VDL's shipped list only inside this process;
with --empty an empty list is used (what users see with no channels); with
--public, made-up Public channels are shown next to one catalogue channel. Starting a player is recorded
instead of run. Buttons are pressed as a person would (their on_release), in a
wide window and then a phone-sized one.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, HERE)

args = [a for a in sys.argv[1:] if not a.startswith("--")]
OUT = args[0]
SHOTS = args[1] if len(args) > 1 else None
EMPTY = "--empty" in sys.argv
PUBLIC = "--public" in sys.argv
HOME = os.path.expanduser("~")
assert "/tmp" in HOME or "scratchpad" in HOME, f"refusing to run with the real HOME ({HOME})"
os.makedirs(os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "vdl"), exist_ok=True)

import vdl_core as core  # noqa: E402
import vdl_live_channels  # noqa: E402
import vdl_public_channels  # noqa: E402
import vdl_live  # noqa: E402
import vdl_live_player  # noqa: E402

core.check_for_update = lambda *a, **k: None


def channel(cid, name, cats, langs, added, regions=()):
    return {"id": cid, "name": name, "country": "TZ", "languages": list(langs), "categories": list(cats),
            "stream": f"https://streams.example.org/{cid}/live.m3u8", "website": "https://example.org",
            "description": f"{name} (made-up channel for this test)", "regions": list(regions),
            "added": added, "authorization": {"class": "A", "evidence": "https://example.org/terms",
                                              "checked": "2026-12-01"}}


vdl_public_channels.PUBLIC = {"schema": 1, "channels": []}     # only the --public run shows any
if EMPTY:
    vdl_live_channels.CATALOGUE = {"schema": 1, "channels": []}
elif PUBLIC:
    vdl_live.PUBLIC_CHANNELS_ON = True                        # on in 3.1.0; set here so the check does not depend on it
    vdl_live_channels.CATALOGUE = {"schema": 1, "channels": [
        channel("habari-test", "Habari Test", ["News"], ["Swahili"], "2026-12-05")]}

    def public(cid, name, cats):
        return {"id": cid, "name": name, "country": "KE", "languages": ["English"], "categories": cats,
                "stream": f"https://streams.example.org/{cid}/index.m3u8", "website": "https://example.org"}
    vdl_public_channels.PUBLIC = {"schema": 1, "channels": [
        public("pub-open-news", "Open News Test", ["News"]),
        public("pub-open-school", "Open School Test", ["Education"]),
        public("pub-bad", "Insecure Test", ["News"]) | {"stream": "http://streams.example.org/x.m3u8"},
        public("pub-yt", "YouTube Public Test", ["News"]) | {"stream": "https://youtu.be/x"},
    ]}
else:
    vdl_live_channels.CATALOGUE = {"schema": 1, "channels": [
        channel("habari-test", "Habari Test", ["News"], ["Swahili"], "2026-12-05"),
        channel("science-test", "Science Test", ["Science"], ["English"], "2025-01-01"),
        channel("local-test", "Local Only Test", ["News"], ["Swahili"], "2025-01-01", regions=["ZZ"]),
        channel("broken-b", "Not Authorized", ["News"], ["English"], "2026-12-05") | {
            "authorization": {"class": "B"}},
        channel("yt-test", "YouTube Test", ["News"], ["English"], "2026-12-05") | {
            "stream": "https://www.youtube.com/watch?v=x"},
    ]}

# ----- a local web server with made-up playlists (My Sources)
import http.server  # noqa: E402
import threading  # noqa: E402

def playlist():
    return (f"#EXTM3U url-tvg=\"{BASE}/guide.xml\"\n"
            "#EXTINF:-1 tvg-id=\"news.test\" group-title=\"News\",My News\nhttps://tv.example.org/news.m3u8\n"
            "#EXTINF:-1,My Music\nhttps://tv.example.org/music.m3u8\n"
            "#EXTINF:-1,Not usable\nrtmp://tv.example.org/x\n").encode()


def guide():
    """A made-up XMLTV guide around the current time (only for My News)."""
    import time
    def t(minutes):
        return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(time.time() + minutes * 60))
    shows = [(-30, 30, "Morning Report", "Made-up headlines for the test."), (30, 90, "Midday Music", ""),
             (90, 150, "Evening Debate", "A made-up debate.")]
    body = "".join(f'<programme start="{t(a)}" stop="{t(b)}" channel="news.test"><title>{n}</title>'
                   f'<desc>{d}</desc></programme>' for a, b, n, d in shows)
    return ('<?xml version="1.0"?><!DOCTYPE tv SYSTEM "xmltv.dtd"><tv><channel id="news.test">'
            f'<display-name>My News</display-name></channel>{body}</tv>').encode()


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/mine.m3u", "/guide.xml"):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(playlist() if self.path == "/mine.m3u" else guide())
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"
threading.Thread(target=SERVER.serve_forever, daemon=True).start()

PLAYED = []
vdl_live_player.desktop_command = lambda ch, which=None: ["recorded-player", ch.stream]
_real_play = vdl_live_player.play


def _record_play(ch):
    PLAYED.append(ch.id)
    return True, ""


vdl_live_player.play = _record_play
CHECKED = []
REFUSE = []                     # when set, the next stream check says the broadcaster refused it


def _record_check(url):
    """Nothing is fetched: the made-up streams answer like streams (unless REFUSE is set)."""
    CHECKED.append(url)
    return "The broadcaster refused this stream (test)." if REFUSE else ""


vdl_live_player.check_stream = _record_check

os.chdir(ROOT_DIR)
import main  # noqa: E402
import vdl_live_ui  # noqa: E402
import vdl_ui as ui  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.metrics import dp  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402

vdl_live_ui.user_region = lambda: "TZ"


def find(widget, cls, text=None):
    for w in widget.walk(restrict=True):
        if isinstance(w, cls) and (text is None or getattr(w, "text", None) == text):
            return w
    return None


def press(button):
    button.dispatch("on_release")


class LiveCheck(main.VDLApp):
    @property
    def name(self):
        return "vdl"

    def on_start(self):
        self.out = {"steps": []}
        self.steps = [self.s_start, self.s_open_live, self.s_search, self.s_category, self.s_sheet,
                      self.s_follow, self.s_following, self.s_watch, self.s_latest, self.s_region,
                      self.s_sources, self.s_add_bad, self.s_add_bad_wait, self.s_add_good,
                      self.s_add_good_wait, self.s_no_guide, self.s_guide_sheet, self.s_guide_sheet_phone,
                      self.s_guide_open, self.s_guide_page,
                      self.s_guide_back, self.s_refused, self.s_refused_wait, self.s_my_channel, self.s_my_following, self.s_remove,
                      self.s_narrow, self.s_narrow_sources, self.s_back, self.s_end]
        if EMPTY:
            self.steps = [self.s_start, self.s_open_live, self.s_empty_pages, self.s_narrow, self.s_end]
        if PUBLIC:
            self.steps = [self.s_start, self.s_open_live, self.s_public, self.s_public_search,
                          self.s_public_sheet, self.s_public_watch, self.s_public_after, self.s_end]
        Clock.schedule_once(self.next_step, 3)

    def next_step(self, dt):
        step = self.steps.pop(0)
        try:
            step()
        except Exception as e:
            self.out.setdefault("errors", []).append(f"{step.__name__}: {e!r}")
            with open(OUT, "w") as f:                # what was seen so far, for the failure report
                json.dump(self.out, f, indent=1, ensure_ascii=False)
            raise
        if self.steps:
            Clock.schedule_once(self.next_step, 1.0)

    @property
    def r(self):
        return self.root_widget

    @property
    def live(self):
        return self.r.ids.live_view

    def shot(self, name):
        if SHOTS:                                    # after the step has been drawn
            path = os.path.join(SHOTS, f"{len(self.out['steps']):02d}-{name}.png")
            Clock.schedule_once(lambda dt: Window.screenshot(name=path), 0.5)

    def rows(self):
        return [w.name for w in reversed(self.live.ids.live_box.children) if isinstance(w, vdl_live_ui.ChannelRow)]

    def sections(self):
        return [w.text for w in reversed(self.live.ids.live_box.children)
                if not isinstance(w, vdl_live_ui.ChannelRow)]

    def sheet(self):
        return next((w for w in Window.children if isinstance(w, vdl_live_ui.ChannelSheet)), None)

    def record(self, name, **extra):
        self.out["steps"].append(dict(name=name, tab=self.r.tab, title=self.r.title_text,
                                      page=self.live.page, rows=self.rows(), message=self.live.message,
                                      **extra))
        self.shot(name)

    # ----- steps
    def s_start(self):
        self.record("start", side_nav=[w.text for w in self.r.walk(restrict=True) if isinstance(w, ui.NavItem)])

    def s_open_live(self):
        press(find(self.r, ui.NavItem, "Live TV"))
        self.record("live", chips=[w.text for w in reversed(self.live.ids.live_chips.children)])

    def s_public(self):
        self.record("public", sections=self.sections())

    def s_public_search(self):
        self.live.ids.live_search.text = "school"
        self.live.show()
        found = self.rows()
        self.live.ids.live_search.text = ""
        self.live.show()
        self.record("public_search", found=found)

    def s_public_sheet(self):
        row = next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == "Open News Test")
        press(row)
        sheet = self.sheet()
        self.record("public_sheet", sheet={"name": sheet.name, "note": sheet.note, "can_watch": sheet.can_watch})

    def s_public_watch(self):
        press(find(self.sheet(), ui.FlatButton, "Watch live"))
        self.record("public_watch")

    def s_public_after(self):
        self.update("public_watch", played=list(PLAYED), checked=list(CHECKED))
        self.record("public_after")

    def s_empty_pages(self):
        pages = {}
        for page in ("following", "latest", "discover"):
            press(find(self.live, vdl_live_ui.LiveTab, {"following": "Following", "latest": "Latest",
                                                         "discover": "Discover"}[page]))
            pages[page] = {"rows": self.rows(), "message": self.live.message}
        self.record("empty_pages", pages=pages)

    def s_search(self):
        self.live.ids.live_search.text = "science"
        self.live.show()                         # (the search waits a moment for typing to stop)
        found = self.rows()
        self.live.ids.live_search.text = "nothing like this"
        self.live.show()
        self.record("search", found=found)
        self.live.ids.live_search.text = ""
        self.live.show()

    def s_category(self):
        press(find(self.live.ids.live_chips, ui.FlatButton, "Science"))
        science = self.rows()
        press(find(self.live.ids.live_chips, ui.FlatButton, "Science"))      # again: all
        self.record("category", science=science)

    def s_sheet(self):
        row = next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == "Habari Test")
        press(row)
        sheet = self.sheet()
        self.record("sheet", sheet={"name": sheet.name, "sub": sheet.sub, "can_watch": sheet.can_watch,
                                    "follow": find(sheet, ui.FlatButton, "Follow") is not None})

    def s_follow(self):
        sheet = self.sheet()
        press(find(sheet, ui.FlatButton, "Follow"))
        self.record("follow", after=find(sheet, ui.FlatButton, "Following") is not None)

    def s_following(self):
        self.sheet().dismiss()
        press(find(self.live, vdl_live_ui.LiveTab, "Following"))
        self.record("following")

    def s_watch(self):
        row = next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == "Habari Test")
        press(row)
        press(find(self.sheet(), ui.FlatButton, "Watch live"))
        self.record("watch")

    def update(self, name, **extra):
        """Add what a step caused once it has happened (the stream check runs in the background)."""
        next(s for s in self.out["steps"] if s["name"] == name).update(extra)

    def s_latest(self):
        self.update("watch", played=list(PLAYED), checked=list(CHECKED))
        closed = self.sheet() is None                 # (a second later: the sheet has closed)
        press(find(self.live, vdl_live_ui.LiveTab, "Latest"))
        self.record("latest", sections=self.sections(), sheet_closed_after_watch=closed)

    def s_region(self):
        press(find(self.live, vdl_live_ui.LiveTab, "Discover"))
        row = next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == "Local Only Test")
        press(row)
        sheet = self.sheet()
        before = list(PLAYED)
        press(find(sheet, ui.FlatButton, "Watch live"))       # disabled: nothing happens
        self.record("region", note=sheet.note, can_watch=sheet.can_watch, played_more=PLAYED != before)
        sheet.dismiss()

    # ----- My Sources
    def add_sheet(self):
        return next((w for w in Window.children if isinstance(w, vdl_live_ui.AddSourceSheet)), None)

    def s_sources(self):
        press(find(self.live, vdl_live_ui.LiveTab, "My Sources"))
        self.record("sources")
        press(find(self.live, ui.FlatButton, "Add a source"))

    def s_add_bad(self):
        sheet = self.add_sheet()
        sheet.ids.source_address.text = BASE + "/missing.m3u"
        press(find(sheet, ui.FlatButton, "Add"))

    def s_add_bad_wait(self):
        sheet = self.add_sheet()
        self.record("add_bad", problem=sheet.problem, still_open=sheet is not None)

    def s_add_good(self):
        sheet = self.add_sheet()
        sheet.ids.source_address.text = BASE + "/mine.m3u"
        sheet.ids.source_name.text = "Home playlist"
        press(find(sheet, ui.FlatButton, "Add"))

    def s_add_good_wait(self):
        self.record("added", source_title=self.live.source_title, sheet_open=self.add_sheet() is not None)

    def open_row(self, name):
        press(next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == name))
        return self.sheet()

    def s_no_guide(self):
        sheet = self.open_row("My Music")                  # no guide id: nothing shown, nothing guessed
        self.record("no_guide", has_guide=sheet.has_guide, now_text=sheet.now_text,
                    next_text=sheet.next_text, guide_button=find(sheet, ui.FlatButton, "Guide").parent.height)
        sheet.dismiss()

    def s_guide_sheet(self):
        sheet = self.open_row("My News")
        self.record("guide_sheet", has_guide=sheet.has_guide, now_text=sheet.now_text, next_text=sheet.next_text)

    def s_guide_sheet_phone(self):
        Window.size = (dp(360), dp(740))
        self.r._check_wide()
        Clock.schedule_once(lambda dt: self._sheet_fit(), 0.3)

    def _sheet_fit(self):
        sheet = self.sheet()
        buttons = [w for w in sheet.walk(restrict=True) if isinstance(w, ui.FlatButton) and w.width > 0]
        self.record("guide_sheet_phone", buttons=[(b.text, round(b.width / dp(1)),
                                                   round(b.texture_size[0] / dp(1))) for b in buttons],
                    inside=all(b.x >= sheet.x - 1 and b.right <= sheet.right + 1 for b in buttons))

    def s_guide_open(self):
        Window.size = (dp(1180), dp(800))
        self.r._check_wide()
        press(find(self.sheet(), ui.FlatButton, "Guide"))

    def s_guide_page(self):
        rows = [(w.title, w.current, w.desc) for w in reversed(self.live.ids.live_box.children)
                if isinstance(w, vdl_live_ui.GuideRow)]
        self.record("guide_page", guide_rows=rows, guide_title=self.live.guide_title,
                    live_tab=self.live.tab, sheet_open=self.sheet() is not None,
                    search_visible=self.live.ids.live_search.opacity > 0,
                    footer=[getattr(w, "text", "") for w in reversed(self.live.ids.live_box.children)
                            if not isinstance(w, vdl_live_ui.GuideRow)])
        press(find(self.live, ui.FlatButton, "Watch live"))

    def s_guide_back(self):
        played = list(PLAYED)
        back = [w for w in self.live.walk(restrict=True) if isinstance(w, ui.IconButton)
                and getattr(w, "kind", "") == "back" and w.parent.opacity > 0 and not w.disabled][0]
        press(back)
        self.record("guide_back", played=played)

    def s_refused(self):
        REFUSE.append(True)
        self.refused_before = list(PLAYED)
        sheet = self.open_row("My Music")
        press(find(sheet, ui.FlatButton, "Watch live"))
        self.record("refused_connecting", said=self.r.message)

    def s_refused_wait(self):
        REFUSE.clear()
        sheet = self.sheet()
        self.record("refused", said=self.r.message, sheet_problem=sheet.problem if sheet else "",
                    sheet_open=sheet is not None,
                    played_more=PLAYED != self.refused_before)

    def s_my_channel(self):
        if self.sheet():
            self.sheet().dismiss()                    # (the refused one, left open for its picture)
        row = next(w for w in self.live.ids.live_box.children if getattr(w, "name", "") == "My News")
        press(row)
        sheet = self.sheet()
        press(find(sheet, ui.FlatButton, "Follow"))
        note = sheet.note
        press(find(sheet, ui.FlatButton, "Watch live"))
        self.record("my_channel", note=note)

    def s_my_following(self):
        self.update("my_channel", played=list(PLAYED))
        press(find(self.live, vdl_live_ui.LiveTab, "Following"))
        following = self.rows()
        press(find(self.live, vdl_live_ui.LiveTab, "Latest"))
        self.record("my_following", following=following)

    def s_remove(self):
        press(find(self.live, vdl_live_ui.LiveTab, "My Sources"))
        before = [w.name for w in self.live.ids.live_box.children if isinstance(w, vdl_live_ui.SourceRow)]
        press(next(w for w in self.live.ids.live_box.children if isinstance(w, vdl_live_ui.SourceRow)))
        self.live.remove_source()
        confirm = [w for w in Window.children if isinstance(w, ModalView)][0]
        press(find(confirm, ui.FlatButton, "Remove"))
        after = [w.name for w in self.live.ids.live_box.children if isinstance(w, vdl_live_ui.SourceRow)]
        press(find(self.live, vdl_live_ui.LiveTab, "Following"))
        self.record("removed", before=before, after=after)
        press(find(self.live, vdl_live_ui.LiveTab, "My Sources"))

    def s_narrow_sources(self):
        tabs = [w for w in self.live.walk(restrict=True) if isinstance(w, vdl_live_ui.LiveTab)]
        right = max(t.right for t in tabs)
        self.record("narrow_sources", tabs_fit=right <= self.live.right + 1,
                    tabs=[t.text for t in tabs])

    def s_narrow(self):
        Window.size = (dp(400), dp(760))
        Clock.schedule_once(lambda dt: None, 0)
        self.r._check_wide()
        press(find(self.r, ui.TabButton, "Library"))
        press(find(self.r, ui.TabButton, "Live TV"))
        self.record("narrow", wide=self.r.wide,
                    tab_buttons=[w.text for w in self.r.walk(restrict=True) if isinstance(w, ui.TabButton)])

    def s_back(self):
        handled = self.r.go_back()
        self.out["back"] = [handled, self.r.tab]

    def s_end(self):
        self.out["store_file"] = os.path.exists(os.path.join(self.user_data_dir, "live.db"))
        with open(OUT, "w") as f:
            json.dump(self.out, f, indent=1, ensure_ascii=False)
        self.stop()


if __name__ == "__main__":
    Window.size = (dp(1180), dp(800))
    LiveCheck().run()
