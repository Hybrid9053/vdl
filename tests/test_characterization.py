"""
v2.9.0 WP1: characterization of code that the v2.9.0 refactor moves out of
main.Root - Activity rows in every state (incl. pausing/cancelling), the
update banner (desktop and Android) and the Activity de-duplication of
retried items. Expected values: tests/golden/characterization_v280.json,
recorded on the unchanged v2.8.0 code (commit 3633264). Never re-record it to
make a refactor pass.

The functions are looked up through main_api() so the same cases keep
working when the code moves into controllers (WP4): only main_api() changes.
Needs a display (importing main loads Kivy); skipped on headless runners.
"""

import json
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
GOLDEN = os.path.join(HERE, "golden", "characterization_v280.json")


def main_api():
    """Where the characterized functions live. Returns (row_data, show_update, listed_jobs, batch_over)."""
    import main
    return (main.Root._row_data, main.Root._show_update.__wrapped__,
            main.Root._listed_jobs, main.Root._batch_over)


def job(status, **kw):
    d = dict(status=status, percent=40.0, stop_requested=False, pause_requested=False,
             downloaded=400, total=1000, title=f"T-{status}", item_id=None, hidden=False)
    d.update(kw)
    j = types.SimpleNamespace(**d)
    j.status_text = lambda: f"S:{status}"
    return j


def mgr(cancelled=False, finished=False):
    return types.SimpleNamespace(cancelled=cancelled, _finished=finished)


def outputs():
    import vdl_core as core
    row_data, show_update, listed_jobs, batch_over = main_api()
    cases = {
        "working": (job(core.WORKING), mgr()), "queued": (job(core.QUEUED), mgr()),
        "merging": (job(core.MERGING), mgr()), "paused": (job(core.PAUSED), mgr()),
        "paused_no_total": (job(core.PAUSED, total=0), mgr()),
        "retry_wait": (job(core.RETRY_WAIT), mgr()), "waiting_network": (job(core.WAITING_NETWORK), mgr()),
        "failed": (job(core.FAILED), mgr()), "cancelled": (job(core.CANCELLED), mgr()),
        "pausing": (job(core.WORKING, stop_requested=True, pause_requested=True), mgr()),
        "cancelling": (job(core.WORKING, stop_requested=True), mgr()),
        "paused_after_stop_over": (job(core.WORKING, stop_requested=True, pause_requested=True),
                                   mgr(finished=True)),
        "cancelled_batch_over": (job(core.QUEUED, stop_requested=True), mgr(cancelled=True, finished=True)),
    }
    root = types.SimpleNamespace(_cancel_time=None)
    root._batch_over = lambda m: batch_over(root, m)
    out = {}
    for name, (j, m) in cases.items():
        r = row_data(root, j, m)
        r.pop("key")
        out[name] = json.loads(json.dumps(r))
    saved = core.IS_ANDROID
    try:
        for android in (False, True):
            core.IS_ANDROID = android
            rt = types.SimpleNamespace(update_text="", _update=None)
            show_update(rt, {"version": "2.9.0", "asset": {"name": "x.apk"}})
            out[f"update_android_{android}"] = rt.update_text
            rt2 = types.SimpleNamespace(update_text="", _update=None)
            show_update(rt2, {"version": "2.9.0"})
            out[f"update_android_{android}_noasset"] = rt2.update_text
    finally:
        core.IS_ANDROID = saved
    a1 = job(core.FAILED, item_id=7, title="old try")
    a2 = job(core.QUEUED, item_id=7, title="retry")
    b = job(core.WORKING, title="b")
    h = job(core.QUEUED, title="hidden", hidden=True)
    rt = types.SimpleNamespace(managers=[types.SimpleNamespace(all_jobs=[a1, b]),
                                         types.SimpleNamespace(all_jobs=[h, a2])])
    out["listed"] = [j.title for j, m in listed_jobs(rt)]
    return out


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class Characterization(unittest.TestCase):
    def test_matches_v280(self):
        with open(GOLDEN) as f:
            golden = json.load(f)
        now = outputs()
        self.assertEqual(sorted(now), sorted(golden))
        for name in golden:
            with self.subTest(case=name):
                self.assertEqual(now[name], golden[name])


if __name__ == "__main__":
    unittest.main()
