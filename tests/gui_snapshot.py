"""
Drive the real VDL desktop app through every screen and write what the user
would see as JSON: python tests/gui_snapshot.py OUT.json

Run by tests/test_gui_smoke.py in a fresh HOME (never the user's own data).
The history is a v2.8.0 history (tests/v28_fixture.py). Offline: the update
check and link previews are replaced by fixed answers. Any uncaught exception
stops the app with a non-zero exit code.
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, HERE)

OUT = sys.argv[1]
HOME = os.path.expanduser("~")
assert "/tmp" in HOME or "scratchpad" in HOME, f"refusing to run with the real HOME ({HOME})"

USER_DATA = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "vdl")
MEDIA = os.path.join(HOME, "Downloads", "Videos")
os.makedirs(USER_DATA, exist_ok=True)

import v28_fixture  # noqa: E402

v28_fixture.build(os.path.join(USER_DATA, "vdl.db"), MEDIA)
with open(os.path.join(USER_DATA, "settings.json"), "w") as f:
    json.dump({"settings": {"legacy_import": "done", "quality": "Best available"}}, f)

import vdl_core as core  # noqa: E402
import vdl_sense  # noqa: E402

FAKE_UPDATE = {"version": "9.9.9", "page_url": "https://example.invalid/release",
               "apk_url": "https://example.invalid/release"}
core.check_for_update = lambda *a, **k: dict(FAKE_UPDATE)
vdl_sense.probe = lambda url, *a, **k: {"kind": "file", "title": "Watch later clip",
                                        "site": "example.com"}

os.chdir(ROOT_DIR)                                    # main.py loads assets/ relative to here
import main  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.metrics import dp  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402

EXCLUDE = {"version", "message", "inset_top", "inset_bottom",    # version changes per release
           "children", "parent", "ids", "cls"}                     # widget tree objects, not content
ADDRESS = re.compile(r" at 0x[0-9a-f]+")
JOB_KEY = re.compile(r"^j\d+$")                                   # Activity keys contain id(job)


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, str):
        value = ADDRESS.sub("", value.replace(HOME, "~"))
        return "j<id>" if JOB_KEY.match(value) else value
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, (int, bool)) or value is None:
        return value
    return clean(repr(value))


def texts(widget):
    """Every visible text in a widget tree (labels and buttons), in tree order."""
    out = []
    for w in widget.walk(restrict=True):
        t = getattr(w, "text", None)
        if isinstance(t, str) and t.strip():
            out.append(t)
    return out


def modal_texts():
    return [texts(w) for w in Window.children if isinstance(w, ModalView)]


def close_modals():
    for w in list(Window.children):
        if isinstance(w, ModalView):
            w.dismiss(animation=False)


class SnapshotApp(main.VDLApp):
    @property
    def name(self):                                  # same data folder as the real app
        return "vdl"

    def on_start(self):
        self.snap = {}
        self.steps = [self.s_collect, self.s_activity, self.s_library, self.s_detail,
                      self.s_settings, self.s_about, self.s_narrow, self.s_sheet, self.s_back, self.s_end]
        Clock.schedule_once(self.next_step, 3)

    def next_step(self, dt, waited=0.0):
        # VDL repaints (opacity 0.99 -> 1 for 50 ms) after a clock gap; slow virtual
        # displays cause such gaps. Capture once that repaint is over (max 5 s).
        if self.root_widget.opacity != 1 and waited < 5:
            Clock.schedule_once(lambda dt: self.next_step(dt, waited + 0.1), 0.1)
            return
        step = self.steps.pop(0)
        step()
        if self.steps:
            Clock.schedule_once(self.next_step, 1.5)

    def state(self):
        r = self.root_widget
        return {name: clean(getattr(r, name)) for name in sorted(r.properties()) if name not in EXCLUDE
                and not name.startswith("_") and isinstance(getattr(r, name),
                                                             (str, int, float, bool, list, dict))}

    def s_collect(self):
        assert self.user_data_dir == USER_DATA, (self.user_data_dir, USER_DATA)
        self.snap["1_collect"] = self.state()

    def s_activity(self):
        self.root_widget.show_tab("activity")
        self.snap["2_activity"] = self.state()

    def s_library(self):
        self.root_widget.show_tab("library")
        self.snap["3_library"] = self.state()

    def s_detail(self):
        r = self.root_widget
        keys = [row.get("key") for row in r.library_data if row.get("key") in r.library_items]
        self.snap["4_library_keys"] = clean(keys)
        self.snap["4_detail"] = []
        for key in keys:                                # wide window: details pane, every item
            r.item_menu(key)
            self.snap["4_detail"].append({"title": clean(r.detail_title), "info": clean(r.detail_info),
                                          "actions": clean(texts(r.ids.detail_pane.ids.detail_actions))})

    def s_settings(self):
        self.root_widget.show_tab("settings")
        self.snap["5_settings"] = self.state()

    def s_about(self):
        self.root_widget.show_about()
        self.snap["6_about"] = clean(modal_texts())
        close_modals()

    def s_narrow(self):
        self.root_widget.go_back()
        Window.size = (dp(400), dp(760))

    def s_sheet(self):
        r = self.root_widget
        r._check_wide()
        self.snap["7_narrow_wide_flag"] = r.wide
        r.show_tab("library")
        keys = [row.get("key") for row in r.library_data if row.get("key") in r.library_items]
        self.snap["7_sheet"] = []
        for key in keys:                                # narrow window: action sheet, every item
            r.item_menu(key)
            self.snap["7_sheet"].append(clean(modal_texts()))
            close_modals()

    def s_back(self):
        r = self.root_widget
        self.snap["8_back"] = [r.go_back(), r.tab, r.go_back()]

    def s_end(self):
        with open(OUT, "w") as f:
            json.dump(self.snap, f, indent=1, sort_keys=True, ensure_ascii=False)
        self.stop()


if __name__ == "__main__":
    Window.size = (dp(1180), dp(800))
    SnapshotApp().run()
