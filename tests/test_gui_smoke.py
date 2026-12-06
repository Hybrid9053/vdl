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
        differences = _diff(expected(golden, current_version()), now)
        self.assertFalse(differences, "screens differ from v2.8.0:\n" + "\n".join(differences[:60]))


class VersionInAbout(unittest.TestCase):
    """Only the About version number may differ from the golden file, and only to __version__."""

    def setUp(self):
        with open(GOLDEN) as f:
            self.golden = json.load(f)

    def screens(self, about_line, version="2.9.0", change=None):
        now = copy.deepcopy(self.golden)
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
