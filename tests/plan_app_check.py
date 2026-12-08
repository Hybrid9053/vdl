"""
v3.0 Phase 2: drive the REAL VDL desktop app through the Plan and write what
the user would see as JSON: python tests/plan_app_check.py OUT.json [SHOTS_DIR]

Run by tests/test_plan_ui.py (RealApp) in a fresh HOME (never the user's own
data), on a v2.8.0 history (tests/v28_fixture.py) that the app upgrades to
schema 4 when it starts. Offline. Buttons are pressed as a person would
(their on_release), in a wide window and then a phone-sized one. Opening a
file is recorded instead of starting the computer's player. With SHOTS_DIR,
screenshots of each step are saved there.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, HERE)

OUT = sys.argv[1]
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
HOME = os.path.expanduser("~")
assert "/tmp" in HOME or "scratchpad" in HOME, f"refusing to run with the real HOME ({HOME})"

USER_DATA = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "vdl")
MEDIA = os.path.join(HOME, "Downloads", "Videos")
os.makedirs(USER_DATA, exist_ok=True)

import v28_fixture  # noqa: E402

IDS = v28_fixture.build(os.path.join(USER_DATA, "vdl.db"), MEDIA)
with open(os.path.join(USER_DATA, "settings.json"), "w") as f:
    json.dump({"settings": {"legacy_import": "done", "quality": "Best available"}}, f)

import vdl_core as core  # noqa: E402
import vdl_files  # noqa: E402
import vdl_sense  # noqa: E402

core.check_for_update = lambda *a, **k: None
vdl_sense.probe = lambda url, *a, **k: {"kind": "file", "title": "Watch later clip", "site": "example.com"}
OPENED = []
vdl_files.open_file = lambda path: OPENED.append(os.path.basename(path))

os.chdir(ROOT_DIR)
import main  # noqa: E402
import vdl_ui as ui  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.metrics import dp  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402


def texts(widget):
    return [w.text for w in widget.walk(restrict=True) if isinstance(getattr(w, "text", None), str)
            and w.text.strip()]


def find(widget, cls, text=None):
    for w in widget.walk(restrict=True):
        if isinstance(w, cls) and (text is None or getattr(w, "text", None) == text):
            return w
    return None


def modals():
    return [w for w in Window.children if isinstance(w, ModalView)]


def press(button):
    button.dispatch("on_release")


class PlanCheck(main.VDLApp):
    @property
    def name(self):
        return "vdl"

    def on_start(self):
        self.out = {"steps": []}
        self.steps = [self.s_start, self.s_later, self.s_plan, self.s_add_from_library, self.s_plan_again,
                      self.s_open_and_done, self.s_done_section, self.s_narrow, self.s_narrow_plan,
                      self.s_back, self.s_end]
        Clock.schedule_once(self.next_step, 3)

    def next_step(self, dt):
        step = self.steps.pop(0)
        try:
            step()
        except Exception as e:                      # recorded, and the run fails
            self.out.setdefault("errors", []).append(f"{step.__name__}: {e!r}")
            raise
        if self.steps:
            Clock.schedule_once(self.next_step, 1.2)

    # ----- helpers
    @property
    def r(self):
        return self.root_widget

    def shot(self, name):
        if SHOTS:
            Window.screenshot(name=os.path.join(SHOTS, f"{len(self.out['steps']):02d}-{name}.png"))

    def plan_view(self):
        box = self.r.ids.plan_box
        view = []
        for w in reversed(box.children):            # (Kivy keeps children last-first)
            if isinstance(w, ui.PlanRow):
                view.append({"row": w.title, "section": w.section, "sub": w.sub, "button": w.action_label,
                             "button2": w.action2_label, "progress": round(w.progress, 3),
                             "missing": w.missing})
            elif getattr(w, "text", "").strip():
                view.append({"text": w.text})
        return view

    def record(self, name, **extra):
        self.out["steps"].append(dict(name=name, tab=self.r.tab, title=self.r.title_text, **extra))
        self.shot(name)

    # ----- steps
    def s_start(self):
        tabs = [w.text for w in self.r.walk(restrict=True) if isinstance(w, ui.TabButton)]
        nav = [w.text for w in self.r.walk(restrict=True) if isinstance(w, ui.NavItem)]
        self.record("start", wide=self.r.wide, tab_buttons=tabs, side_nav=nav,
                    schema=self.r.history.schema_version)

    def s_later(self):
        self.r._refresh_collect()
        later = find(self.r.ids.sm.get_screen("collect"), ui.FlatButton, "Later")
        self.out["collect_before"] = [d["title"] for d in self.r.collect_data]
        press(later)
        self.r._collect_dirty = True
        self.r._refresh_collect()
        self.record("later", collect_after=[d["title"] for d in self.r.collect_data], message=self.r.message)

    def s_plan(self):
        press(find(self.r, ui.NavItem, "Plan"))     # wide window: the side navigation
        self.record("plan", plan=self.plan_view())

    def s_add_from_library(self):
        press(find(self.r, ui.NavItem, "Library"))
        key = f"lib:{IDS['audio']}"                 # Taarab live (finished, not in the Plan)
        self.r.item_menu(key)                       # wide: the details pane
        actions = texts(self.r.ids.detail_pane.ids.detail_actions)
        press(find(self.r.ids.detail_pane.ids.detail_actions, ui.FlatButton, "Add to Up next"))
        after = texts(self.r.ids.detail_pane.ids.detail_actions)
        self.record("add_from_library", actions=actions, actions_after=after, message=self.r.message,
                    continue_strip=self.r.continue_count)

    def s_plan_again(self):
        press(find(self.r, ui.NavItem, "Plan"))
        self.record("plan_again", plan=self.plan_view())

    def s_open_and_done(self):
        rows = {w.title: w for w in self.r.ids.plan_box.children if isinstance(w, ui.PlanRow)}
        taarab = rows["Taarab live"]
        play = find(taarab, ui.FlatButton, taarab.action_label)
        press(play)                                  # desktop: opens in the default player
        self.r.refresh_plan()
        rows = {w.title: w for w in self.r.ids.plan_box.children if isinstance(w, ui.PlanRow)}
        opened = dict(sub=rows["Taarab live"].sub, section=rows["Taarab live"].section,
                      button2=rows["Taarab live"].action2_label)
        press(find(rows["Taarab live"], ui.FlatButton, "Done"))
        self.record("open_and_done", opened=opened, files_opened=list(OPENED), plan=self.plan_view())

    def s_done_section(self):
        header = next(w for w in self.r.ids.plan_box.children
                      if isinstance(w, ui.FlatButton) and w.text.startswith("DONE"))
        press(header)
        rows = {w.title: w for w in self.r.ids.plan_box.children if isinstance(w, ui.PlanRow)}
        press(rows["Taarab live"])                  # tap the row: its menu
        menu = [texts(m) for m in modals()]
        for m in modals():
            m.dismiss(animation=False)
        self.record("done_section", plan=self.plan_view(), menu=menu)

    def s_narrow(self):
        Window.size = (dp(400), dp(760))
        # a phone-wide Collect row with a long quality chip and a subtitles chip: Later must still fit
        self.narrow_row = ui.PendingRow(size_hint=(None, None), size=(dp(390), dp(88)))
        self.narrow_row.title, self.narrow_row.chip = "Ocean", "Original file  -  39.5 MB (1080p, 60 fps)"
        self.narrow_row.chip2, self.narrow_row.action, self.narrow_row.action2 = "Subtitles", "Get", "Remove"
        Window.add_widget(self.narrow_row)

    def s_narrow_plan(self):
        self.r._check_wide()
        press(find(self.r, ui.TabButton, "Library"))
        press(find(self.r, ui.TabButton, "Plan"))   # phone: the bottom tab bar
        tabs = [w.text for w in self.r.walk(restrict=True) if isinstance(w, ui.TabButton)]
        later = self.narrow_row.ids.later
        chips = later.parent
        self.out["narrow_row"] = dict(later_inside=later.right <= chips.right + 1,
                                      chip_shortened=bool(chips.children[-1].shorten),
                                      chip_inside=chips.children[-1].right <= later.x)
        self.record("narrow_plan", wide=self.r.wide, tab_buttons=tabs, plan=self.plan_view())
        Window.remove_widget(self.narrow_row)              # (after the screenshot: it shows the row)

    def s_back(self):
        self.out["back"] = [self.r.go_back(), self.r.tab, self.r.go_back()]

    def s_end(self):
        with open(OUT, "w") as f:
            json.dump(self.out, f, indent=1, ensure_ascii=False)
        self.stop()


if __name__ == "__main__":
    Window.size = (dp(1180), dp(800))
    PlanCheck().run()
