"""
v2.9.0 WP1: the whole desktop app, screen by screen, must look exactly as it
did in v2.8.0.

tests/gui_snapshot.py starts the real app (fresh HOME, a v2.8.0 history,
offline) and records every screen's visible state; the result must equal
tests/golden/gui_v280.json, recorded on the unchanged v2.8.0 code
(commit 3633264). A difference means behaviour changed: fix the code, never
re-record the golden file to make this pass (re-recording is only allowed
for an intended, approved change, and must be noted in the test report).
Needs a display (Kivy window); skipped on headless runners.

One difference is expected (v2.9.0 WP6, owner's decision D1): the About
screen shows the app's version, so its line "... version 2.8.0" must show
the current vdl_core.__version__ instead. Only that version number may
differ; the golden file itself is not changed. The checks of that rule
(VersionInAbout) need no display.

v3.0 Phase 1 (data safety, approved milestone) adds one action: "Delete
file" (shown just before "Remove from Library" for a download whose file
exists - on the desktop exactly the entries that offer "Show in folder").
expected() inserts it there and nowhere else; the golden file is unchanged.
The new Settings lines (storage figures, backup buttons) are KV texts, not
Root properties, so the snapshot does not record them.

v3.0 Phase 2 (the Plan, approved milestone) adds one action to the menu of a
finished download whose file exists, right after "Spaces": "Add to Up next",
or "Remove from Plan" when it is in the Plan already. In the v2.8.0 history
the only entry in the Plan is the part-watched video (the upgrade puts
today's Continue Watching into Plan > Continue) - the one entry that offers
"Play from the beginning". with_plan_action() inserts exactly that; the
golden file is unchanged. The Plan screen itself, its tab and the "Later"
button in Collect are KV, not Root properties (the snapshot doesn't record
them); they are checked by tests/test_plan_ui.py. Collect stays the screen VDL
opens on (1_collect, 8_back are unchanged).

v3.0 Phase 3 (media experience, approved): a download whose file was deleted
or moved and that came from a web link can be downloaded again. In the v2.8.0
history that is exactly "Gone video" (https://example.com/gone.mp4): its row
button reads "Get again" (primary) instead of "Remove", and its menu lists
"Download again" first. with_get_again() inserts exactly that; the golden
file is unchanged.

v3.1.1 (photos, owner's decision 2026-12-18): the Library gets a sixth filter,
"Photos", after "Files". Once the Library has been refreshed (3_library,
5_settings) its chip list ends with "Photos" (with its count when there are
photos - none in the v2.8.0 history). with_photos_chip() adds exactly that;
the golden file is unchanged.
"""

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden", "gui_v280.json")
ROOT = os.path.dirname(HERE)

# The About screen's version line as recorded in the golden file (v2.8.0)
ABOUT_LINE = ("6_about", 0, 1)
ABOUT_V280 = "Collect. Understand. Organize. Continue.  -  version 2.8.0"


def current_version():
    """vdl_core.__version__, read from the source (the single version source)."""
    with open(os.path.join(ROOT, "vdl_core.py"), encoding="utf-8") as f:
        return re.search(r'^__version__ = "([^"]+)"$', f.read(), re.M).group(1)


def expected(golden, version):
    """The golden snapshot with only the About version number set to `version`."""
    out = copy.deepcopy(golden)
    screen, row, col = ABOUT_LINE
    if out[screen][row][col] != ABOUT_V280:
        raise AssertionError(f"golden About line changed: {out[screen][row][col]!r}")
    out[screen][row][col] = ABOUT_V280[:-len("2.8.0")] + version
    return with_get_again(with_plan_action(with_delete_file(out)))


DELETE_FILE = "Delete file"


def _add_delete_file(actions):
    if "Show in folder" not in actions or DELETE_FILE in actions:
        return actions
    at = actions.index("Remove from Library")
    return actions[:at] + [DELETE_FILE] + actions[at:]


def with_delete_file(snapshot):
    """v3.0 Phase 1: "Delete file" before "Remove from Library" where the file exists."""
    out = copy.deepcopy(snapshot)
    for pane in out.get("4_detail", []):
        pane["actions"] = _add_delete_file(pane["actions"])
    out["7_sheet"] = [[_add_delete_file(texts) for texts in sheet] for sheet in out.get("7_sheet", [])]
    return out


ADD_TO_PLAN, REMOVE_FROM_PLAN = "Add to Up next", "Remove from Plan"


def _add_plan_action(actions):
    if "Show in folder" not in actions or ADD_TO_PLAN in actions or REMOVE_FROM_PLAN in actions:
        return actions
    at = actions.index("Spaces") + 1
    label = REMOVE_FROM_PLAN if "Play from the beginning" in actions else ADD_TO_PLAN
    return actions[:at] + [label] + actions[at:]


def with_plan_action(snapshot):
    """v3.0 Phase 2: the Plan action after "Spaces" where the file exists."""
    out = copy.deepcopy(snapshot)
    for pane in out.get("4_detail", []):
        pane["actions"] = _add_plan_action(pane["actions"])
    out["7_sheet"] = [[_add_plan_action(texts) for texts in sheet] for sheet in out.get("7_sheet", [])]
    return out


GET_AGAIN_TITLE, DOWNLOAD_AGAIN = "Gone video", "Download again"


def with_get_again(snapshot):
    """v3.0 Phase 3: "Get again" / "Download again" for the missing web download."""
    out = copy.deepcopy(snapshot)
    for screen in out.values():
        for row in (screen.get("library_data", []) if isinstance(screen, dict) else []):
            if row.get("title") == GET_AGAIN_TITLE and row.get("action") == "Remove":
                row["action"], row["action_style"] = "Get again", "primary"
    for pane in out.get("4_detail", []):
        if pane.get("title") == GET_AGAIN_TITLE and DOWNLOAD_AGAIN not in pane["actions"]:
            pane["actions"] = [DOWNLOAD_AGAIN] + pane["actions"]
    out["7_sheet"] = [[texts[:1] + [DOWNLOAD_AGAIN] + texts[1:]
                       if texts and texts[0] == GET_AGAIN_TITLE and DOWNLOAD_AGAIN not in texts else texts
                       for texts in sheet] for sheet in out.get("7_sheet", [])]
    return out


def with_photos_chip(snapshot):
    """v3.1.1: a refreshed Library chip list ends with "Photos" (see the docstring)."""
    out = copy.deepcopy(snapshot)
    for screen in out.values():
        chips = screen.get("chip_labels") if isinstance(screen, dict) else None
        if chips and any("  " in c for c in chips):         # refreshed: counts are shown
            chips.append("Photos")
    return out


def _same_number(a, b):
    return (isinstance(a, (int, float)) and isinstance(b, (int, float))
            and not isinstance(a, bool) and not isinstance(b, bool) and a == b)


def _diff(a, b, path=""):
    if _same_number(a, b):                 # 800 and 800.0: same value, window-system type
        return []
    if type(a) is not type(b):
        return [f"{path}: {a!r} -> {b!r}"]
    if isinstance(a, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: {'missing now' if k not in b else 'new'}")
            else:
                out += _diff(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}: {len(a)} entries -> {len(b)}"] + _diff(a[:len(b)], b[:len(a)], path)
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in _diff(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {a!r} -> {b!r}"]


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class GuiSmoke(unittest.TestCase):
    def test_every_screen_matches_v280(self):
        with tempfile.TemporaryDirectory() as home:
            out = os.path.join(home, "snapshot.json")
            env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                       KIVY_HOME=os.path.join(home, ".kivy"), TZ="UTC", KIVY_NO_ARGS="1")
            run = subprocess.run([sys.executable, os.path.join(HERE, "gui_snapshot.py"), out],
                                 env=env, capture_output=True, text=True, timeout=180)
            log = run.stdout + run.stderr
            self.assertEqual(run.returncode, 0, f"app crashed:\n{log[-4000:]}")
            self.assertNotIn("Traceback", log, log[-4000:])
            with open(out) as f:
                now = json.load(f)
        with open(GOLDEN) as f:
            golden = json.load(f)
        differences = _diff(with_photos_chip(expected(golden, current_version())), now)   # (v3.1.1)
        self.assertFalse(differences, "screens differ from v2.8.0:\n" + "\n".join(differences[:60]))


class VersionInAbout(unittest.TestCase):
    """Only the About version number may differ from the golden file, and only to __version__."""

    def setUp(self):
        with open(GOLDEN) as f:
            self.golden = json.load(f)

    def screens(self, about_line, version="2.9.0", change=None):
        now = with_get_again(with_plan_action(with_delete_file(self.golden)))   # (v3.0 Phase 1-3, see the docstring)
        now["6_about"][0][1] = about_line
        if change:
            change(now)
        return _diff(expected(self.golden, version), now)

    def test_the_current_version_is_accepted(self):
        self.assertEqual(self.screens(ABOUT_V280.replace("2.8.0", "2.9.0")), [])
        self.assertEqual(self.screens(ABOUT_V280, version="2.8.0"), [])
        self.assertEqual(_diff(expected(self.golden, current_version()),
                               expected(self.golden, current_version())), [])

    def test_any_other_version_fails(self):
        for line in (ABOUT_V280,                                    # still the old number
                     ABOUT_V280.replace("2.8.0", "2.9.1"),          # not __version__
                     ABOUT_V280.replace("2.8.0", "2.9.0 ")):
            with self.subTest(line=line):
                self.assertTrue(self.screens(line))

    def test_any_other_about_text_fails(self):
        for line in (ABOUT_V280.replace("Organize", "Organise").replace("2.8.0", "2.9.0"),
                     ABOUT_V280.replace("version", "v").replace("2.8.0", "2.9.0"),
                     "Collect. Understand. Organize. Continue.  -  version 2.9.0!"):
            with self.subTest(line=line):
                self.assertTrue(self.screens(line))
        other = self.screens(ABOUT_V280.replace("2.8.0", "2.9.0"),
                             change=lambda s: s["6_about"][0].__setitem__(2, "Made by:"))
        self.assertEqual(other, ["/6_about[0][2]: 'Made by' -> 'Made by:'"])

    def test_the_version_elsewhere_is_not_excused(self):
        def put_version_elsewhere(s):
            s["6_about"][0][3] = s["6_about"][0][3] + " 2.9.0"
        self.assertTrue(self.screens(ABOUT_V280.replace("2.8.0", "2.9.0"), change=put_version_elsewhere))

    def test_delete_file_only_where_the_file_exists(self):
        got = with_delete_file(self.golden)
        for before, after in zip(self.golden["7_sheet"], got["7_sheet"]):
            added = [t for t in after[0] if t not in before[0]]
            self.assertEqual(added, [DELETE_FILE] if "Show in folder" in before[0] else [])
        self.assertEqual(got["4_detail"][0], self.golden["4_detail"][0])      # "Gone video": no file
        self.assertEqual({k: v for k, v in got.items() if k not in ("4_detail", "7_sheet")},
                         {k: v for k, v in self.golden.items() if k not in ("4_detail", "7_sheet")})

    def test_plan_action_only_where_the_file_exists(self):
        got = with_plan_action(self.golden)
        added = {d["title"]: [a for a in g["actions"] if a not in d["actions"]]
                 for d, g in zip(self.golden["4_detail"], got["4_detail"])}
        self.assertEqual(added, {"Gone video": [], "Ubuntu ISO": [ADD_TO_PLAN], "Taarab live": [ADD_TO_PLAN],
                                 "Serengeti migration": [REMOVE_FROM_PLAN]})
        for sheet in got["7_sheet"]:
            texts = sheet[0]
            if ADD_TO_PLAN in texts or REMOVE_FROM_PLAN in texts:
                self.assertEqual(texts.index("Spaces") + 1, texts.index(
                    ADD_TO_PLAN if ADD_TO_PLAN in texts else REMOVE_FROM_PLAN))
        self.assertEqual({k: v for k, v in got.items() if k not in ("4_detail", "7_sheet")},
                         {k: v for k, v in self.golden.items() if k not in ("4_detail", "7_sheet")})

    def test_get_again_only_for_the_missing_web_download(self):
        got = with_get_again(self.golden)
        for screen in ("3_library", "5_settings"):
            changed = [(g["title"], g["action"], g["action_style"])
                       for d, g in zip(self.golden[screen]["library_data"], got[screen]["library_data"]) if d != g]
            self.assertEqual(changed, [(GET_AGAIN_TITLE, "Get again", "primary")])
        added = {d["title"]: [a for a in g["actions"] if a not in d["actions"]]
                 for d, g in zip(self.golden["4_detail"], got["4_detail"])}
        self.assertEqual(added, {"Gone video": [DOWNLOAD_AGAIN], "Ubuntu ISO": [], "Taarab live": [],
                                 "Serengeti migration": []})
        sheets = {s[0][0]: s[0] for s in got["7_sheet"]}
        self.assertEqual(sheets["Gone video"][1], DOWNLOAD_AGAIN)
        self.assertEqual(sum(DOWNLOAD_AGAIN in s for s in sheets.values()), 1)
        same = ("3_library", "5_settings", "4_detail", "7_sheet")
        self.assertEqual({k: v for k, v in got.items() if k not in same},
                         {k: v for k, v in self.golden.items() if k not in same})

    def test_a_changed_golden_file_is_refused(self):
        golden = copy.deepcopy(self.golden)
        golden["6_about"][0][1] = "something else"
        with self.assertRaises(AssertionError):
            expected(golden, "2.9.0")

    def test_the_golden_file_is_unchanged(self):
        # recorded on v2.8.0 code and added in v2.9.0 WP1; it must stay exactly as added
        def git(*args):
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                  check=True).stdout
        try:
            added = git("log", "--diff-filter=A", "--format=%H", "--", "tests/golden/gui_v280.json").split()
            old = git("show", f"{added[-1]}:tests/golden/gui_v280.json")
        except (OSError, subprocess.CalledProcessError, IndexError):
            self.skipTest("git history not available (shallow CI checkout)")
        with open(GOLDEN) as f:
            self.assertEqual(f.read(), old)

if __name__ == "__main__":
    unittest.main()
