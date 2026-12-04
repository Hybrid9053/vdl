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
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden", "gui_v280.json")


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
        differences = _diff(golden, now)
        self.assertFalse(differences, "screens differ from v2.8.0:\n" + "\n".join(differences[:60]))


if __name__ == "__main__":
    unittest.main()
