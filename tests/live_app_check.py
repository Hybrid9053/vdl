"""
v3.1: drive the REAL VDL desktop app through Live TV and write what the user
would see as JSON: python tests/live_app_check.py OUT.json [SHOTS_DIR] [--empty]

Run by tests/test_live_ui.py in a fresh HOME (never the user's own data).
The channels are MADE UP for the test (example.org addresses, nothing is
played or fetched) and replace VDL's shipped list only inside this process;
with --empty the shipped (empty) list is used. Starting a player is recorded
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
HOME = os.path.expanduser("~")
assert "/tmp" in HOME or "scratchpad" in HOME, f"refusing to run with the real HOME ({HOME})"
os.makedirs(os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "vdl"), exist_ok=True)

import vdl_core as core  # noqa: E402
import vdl_live_channels  # noqa: E402
import vdl_live_player  # noqa: E402

core.check_for_update = lambda *a, **k: None


def channel(cid, name, cats, langs, added, regions=()):
    return {"id": cid, "name": name, "country": "TZ", "languages": list(langs), "categories": list(cats),
            "stream": f"https://streams.example.org/{cid}/live.m3u8", "website": "https://example.org",
            "description": f"{name} (made-up channel for this test)", "regions": list(regions),
            "added": added, "authorization": {"class": "A", "evidence": "https://example.org/terms",
                                              "checked": "2026-12-01"}}


if not EMPTY:
    vdl_live_channels.CATALOGUE = {"schema": 1, "channels": [
        channel("habari-test", "Habari Test", ["News"], ["Swahili"], "2026-12-05"),
        channel("science-test", "Science Test", ["Science"], ["English"], "2025-01-01"),
        channel("local-test", "Local Only Test", ["News"], ["Swahili"], "2025-01-01", regions=["ZZ"]),
        channel("broken-b", "Not Authorized", ["News"], ["English"], "2026-12-05") | {
            "authorization": {"class": "B"}},
        channel("yt-test", "YouTube Test", ["News"], ["English"], "2026-12-05") | {
            "stream": "https://www.youtube.com/watch?v=x"},
    ]}

PLAYED = []
vdl_live_player.desktop_command = lambda ch, which=None: ["recorded-player", ch.stream]
_real_play = vdl_live_player.play


def _record_play(ch):
    PLAYED.append(ch.id)
    return True, ""


vdl_live_player.play = _record_play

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
                      self.s_narrow, self.s_back, self.s_end]
        if EMPTY:
            self.steps = [self.s_start, self.s_open_live, self.s_empty_pages, self.s_narrow, self.s_end]
        Clock.schedule_once(self.next_step, 3)

    def next_step(self, dt):
        step = self.steps.pop(0)
        try:
            step()
        except Exception as e:
            self.out.setdefault("errors", []).append(f"{step.__name__}: {e!r}")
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
        self.record("watch", played=list(PLAYED))

    def s_latest(self):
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
