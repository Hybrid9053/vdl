"""
v2.9.0 WP3: VDL's Android glue moved from main.py to vdl_android.py, unchanged.

* Moved unchanged: every moved function, class and constant is, statement for
  statement, the one in v2.8.0's main.py (git tag v2.8.0; skipped without it).
* main.py still has every name (imported from vdl_android, defined nowhere
  else), and android_preload_classes() is still called on the main thread in
  on_start, before the first background thread can need the Java classes.
* vdl_android needs no Kivy, so the behaviour checks below run headless with
  fake Android objects.
"""

import ast
import io
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import vdl_android  # noqa: E402
import vdl_core as core  # noqa: E402

MOVED_FUNCTIONS = ["android_public_dir", "android_output_dir", "android_abi", "android_preload_classes",
                   "android_system_bar_insets", "notify_finished", "android_background_service",
                   "android_ask_notification_permission", "android_keep_screen_on",
                   "android_intent_links", "android_copy_torrent", "open_url"]
MOVED_CLASSES = ["ServiceKeeper"]
MOVED_CONSTANTS = ["_JAVA", "SERVICE_WAIT_LIMIT"]
MOVED = MOVED_FUNCTIONS + MOVED_CLASSES + MOVED_CONSTANTS


def top_level(tree):
    """name -> ast.dump of every top-level def, class and simple assignment."""
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = ast.dump(node)
    return out


def read(name):
    with open(os.path.join(ROOT, name)) as f:
        return f.read()


class MovedUnchanged(unittest.TestCase):
    def test_same_code_as_v280_main(self):
        try:
            released = subprocess.run(["git", "show", "v2.8.0:main.py"], cwd=ROOT,
                                      capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        old = top_level(ast.parse(released))
        new = top_level(ast.parse(read("vdl_android.py")))
        for name in MOVED:
            with self.subTest(name=name):
                self.assertIn(name, old, "not in v2.8.0's main.py")
                self.assertIn(name, new, "missing from vdl_android.py")
                self.assertEqual(new[name], old[name], f"{name} changed while moving")

    def test_nothing_else_in_vdl_android(self):
        names = set(top_level(ast.parse(read("vdl_android.py"))))
        self.assertEqual(names, set(MOVED))


class MainStillHasEveryName(unittest.TestCase):
    def setUp(self):
        self.tree = ast.parse(read("main.py"))

    def test_imported_from_vdl_android_and_not_redefined(self):
        imported = {a.name for node in self.tree.body if isinstance(node, ast.ImportFrom)
                    and node.module == "vdl_android" for a in node.names}
        self.assertEqual(imported, set(MOVED))
        self.assertFalse(set(MOVED) & set(top_level(self.tree)), "defined again in main.py")

    def _method(self, tree, name):
        app = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VDLApp")
        return next(n for n in app.body if isinstance(n, ast.FunctionDef) and n.name == name)

    def test_preload_classes_still_first_on_the_main_thread(self):
        # VDLApp.build (main thread) -> _setup_android: the Java classes are
        # loaded before aria2 is started, before the notification permission
        # and the insets are asked for, and before the start link is handled.
        source = ast.get_source_segment(read("main.py"), self._method(self.tree, "_setup_android"))
        preload = source.index("android_preload_classes()")
        for later in ("self._apply_insets()", "core.prestart_aria2(", "android_ask_notification_permission()",
                      "Clock.schedule_once(lambda dt: self._on_new_intent(start_intent)"):
            self.assertLess(preload, source.index(later), later)
        build = ast.get_source_segment(read("main.py"), self._method(self.tree, "build"))
        self.assertIn("self._setup_android()", build)

    def test_start_up_sequence_same_as_v280(self):
        try:
            released = subprocess.run(["git", "show", "v2.8.0:main.py"], cwd=ROOT,
                                      capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        old = ast.parse(released)
        for name in ("build", "_setup_android", "_apply_insets", "_on_new_intent"):
            with self.subTest(method=name):
                self.assertEqual(ast.dump(self._method(self.tree, name)), ast.dump(self._method(old, name)))


class NoKivy(unittest.TestCase):
    def test_imports_without_kivy(self):
        code = "import sys, vdl_android; print('kivy' in sys.modules)"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "False")


class FakeIntent:
    def __init__(self, action, text=None, data=None, uri=None, boom=False):
        self.action, self.text, self.data, self.uri, self.boom = action, text, data, uri, boom

    def getAction(self):
        if self.boom:
            raise RuntimeError("binder gone")
        return self.action

    def getStringExtra(self, key):
        assert key == "android.intent.extra.TEXT"
        return self.text

    def getDataString(self):
        return self.data

    def getData(self):
        return self.uri


class IntentLinks(unittest.TestCase):
    def test_share_menu_text_is_not_started(self):
        self.assertEqual(vdl_android.android_intent_links(
            FakeIntent("android.intent.action.SEND", text="https://a.example/v")), ("https://a.example/v", False))
        self.assertEqual(vdl_android.android_intent_links(
            FakeIntent("android.intent.action.SEND", text=None)), ("", False))

    def test_tapped_links_start_now(self):
        for data in ("magnet:?xt=urn:btih:abc", "https://a.example/f.mp4", "HTTP://A.EXAMPLE/x"):
            self.assertEqual(vdl_android.android_intent_links(
                FakeIntent("android.intent.action.VIEW", data=data)), (data, True))

    def test_nothing_or_unknown(self):
        self.assertEqual(vdl_android.android_intent_links(None), ("", False))
        self.assertEqual(vdl_android.android_intent_links(FakeIntent("android.intent.action.MAIN")), ("", False))
        uri = types.SimpleNamespace(getScheme=lambda: "ftp")
        self.assertEqual(vdl_android.android_intent_links(
            FakeIntent("android.intent.action.VIEW", data="ftp://x", uri=uri)), ("", False))

    def test_torrent_file_is_copied_and_started(self):
        uri = types.SimpleNamespace(getScheme=lambda: "content")
        with mock.patch.object(vdl_android, "android_copy_torrent", return_value="/data/t/a b.torrent") as cp:
            got = vdl_android.android_intent_links(FakeIntent("android.intent.action.VIEW",
                                                              data="content://x/1", uri=uri))
        cp.assert_called_once_with(uri)
        self.assertEqual(got, ("file:///data/t/a%20b.torrent", True))

    def test_errors_are_reported_not_raised(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(vdl_android.android_intent_links(FakeIntent("x", boom=True)), ("", False))
        self.assertIn("could not read the link from Android", out.getvalue())


class FakeService:
    def __init__(self):
        self.calls = []

    def notifyFinished(self, *a):
        self.calls.append(("notifyFinished",) + a)

    def update(self, *a):
        self.calls.append(("update",) + a)

    def stop(self, *a):
        self.calls.append(("stop",) + a)


def job(**kw):
    base = dict(status=core.DONE, title="Clip", url="https://a.example/v", filepath="/x/Clip.mp4",
                error=None, item_id=7, speed=0)
    base.update(kw)
    return types.SimpleNamespace(**base)


class Notifications(unittest.TestCase):
    def setUp(self):
        self.service = FakeService()
        patcher = mock.patch.dict(vdl_android._JAVA, {"activity": "ACT", "service": self.service}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_android_ready_and_failed(self):
        with mock.patch.object(core, "IS_ANDROID", True):
            vdl_android.notify_finished(job())
            vdl_android.notify_finished(job(status=core.FAILED, error="HTTP 403", item_id=100007))
            vdl_android.notify_finished(job(status=core.FAILED, error=None, item_id=None, title=""))
        self.assertEqual(self.service.calls[0], ("notifyFinished", "ACT", 7, "Ready: Clip", "Saved to Clip.mp4"))
        self.assertEqual(self.service.calls[1], ("notifyFinished", "ACT", 7, "Download failed: Clip", "HTTP 403"))
        url = "https://a.example/v"
        self.assertEqual(self.service.calls[2], ("notifyFinished", "ACT", abs(hash(url)) % 100000,
                                                 "Download failed: " + url, "Tap to see the details in VDL"))

    def test_desktop_uses_notify_send_when_present(self):
        with mock.patch.object(core, "IS_ANDROID", False), \
                mock.patch.object(vdl_android.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(vdl_android.subprocess, "Popen") as popen:
            vdl_android.notify_finished(job(title="T" * 200))
        args = popen.call_args[0][0]
        self.assertEqual(args[:4], ["notify-send", "-a", "VDL", "Ready: " + "T" * 120])
        with mock.patch.object(core, "IS_ANDROID", False), \
                mock.patch.object(vdl_android.shutil, "which", return_value=None), \
                mock.patch.object(vdl_android.subprocess, "Popen") as popen:
            vdl_android.notify_finished(job())
        popen.assert_not_called()

    def test_failure_is_printed_not_raised(self):
        vdl_android._JAVA.clear()
        out = io.StringIO()
        with mock.patch.object(core, "IS_ANDROID", True), redirect_stdout(out):
            vdl_android.notify_finished(job())
        self.assertIn("notification failed", out.getvalue())

    def test_background_service_update_and_stop(self):
        vdl_android.android_background_service("2 downloading")
        vdl_android.android_background_service(None)
        self.assertEqual(self.service.calls, [("update", "ACT", "2 downloading"), ("stop", "ACT")])
        vdl_android._JAVA.clear()
        out = io.StringIO()
        with redirect_stdout(out):
            vdl_android.android_background_service("x")          # before preload: no crash
        self.assertIn("background service unavailable", out.getvalue())


class Keeper(unittest.TestCase):
    def test_desktop_starts_no_thread(self):
        keeper = vdl_android.ServiceKeeper(types.SimpleNamespace(managers=[]))
        with mock.patch.object(core, "IS_ANDROID", False):
            keeper.ensure_running()
        self.assertIsNone(keeper.thread)

    def test_follows_downloads_then_stops(self):
        service = FakeService()
        working = job(status=core.WORKING, speed=1024 * 1024)
        manager = types.SimpleNamespace(_finished=False, all_jobs=[working, job()])
        root = types.SimpleNamespace(managers=[manager], scheduler=None)
        keeper = vdl_android.ServiceKeeper(root)
        real_sleep = time.sleep
        fast = types.SimpleNamespace(time=time.time, sleep=lambda s: real_sleep(0.02))
        with mock.patch.dict(vdl_android._JAVA, {"activity": "ACT", "service": service}, clear=True), \
                mock.patch.object(core, "IS_ANDROID", True), mock.patch.object(vdl_android, "time", fast):
            keeper.ensure_running()
            thread = keeper.thread
            deadline = time.time() + 5
            while not service.calls and time.time() < deadline:
                real_sleep(0.01)
            manager._finished = True
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(keeper.thread)
        self.assertEqual(service.calls[0],
                         ("update", "ACT", f"1 downloading  -  {core.human_size(1024 * 1024)}/s  -  1/2 done"))
        self.assertEqual(service.calls[-1], ("stop", "ACT"))

    def test_waiting_downloads_keep_the_service_a_while(self):
        service = FakeService()
        root = types.SimpleNamespace(managers=[], scheduler=types.SimpleNamespace(count_waiting=lambda: 2))
        keeper = vdl_android.ServiceKeeper(root)
        real_sleep = time.sleep
        fast = types.SimpleNamespace(time=time.time, sleep=lambda s: real_sleep(0.02))
        with mock.patch.dict(vdl_android._JAVA, {"activity": "ACT", "service": service}, clear=True), \
                mock.patch.object(core, "IS_ANDROID", True), mock.patch.object(vdl_android, "time", fast):
            keeper.ensure_running()
            thread = keeper.thread
            deadline = time.time() + 5
            while not service.calls and time.time() < deadline:
                real_sleep(0.01)
            root.scheduler = None                                 # nothing waits any more
            thread.join(5)
        self.assertEqual(service.calls[0], ("update", "ACT", "2 waiting - VDL continues them automatically"))
        self.assertEqual(service.calls[-1], ("stop", "ACT"))
        self.assertEqual(vdl_android.SERVICE_WAIT_LIMIT, 30 * 60)


class Desktop(unittest.TestCase):
    def test_open_url_uses_the_web_browser(self):
        with mock.patch.object(core, "IS_ANDROID", False), mock.patch("webbrowser.open") as wb:
            vdl_android.open_url("https://example.invalid/x")
        wb.assert_called_once_with("https://example.invalid/x")

    def test_android_only_helpers_are_harmless_without_android(self):
        self.assertIsNone(vdl_android.android_abi())
        vdl_android.android_ask_notification_permission()
        vdl_android.android_keep_screen_on(True)
        self.assertTrue(threading.current_thread() is threading.main_thread())


if __name__ == "__main__":
    unittest.main()
