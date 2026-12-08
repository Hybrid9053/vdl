"""
Phase 3 WP3 (2.9.0 known issue B3): an interrupted 16-connection (aria2)
download must never be saved as finished while it is incomplete.

Cause found in the Phase 3 investigation: aria2 writes straight to the final
file name. When it cannot resume (a server without Range support), VDL falls
back to the normal downloader, which found aria2's partial file under that
name, took it as "already downloaded" and VDL recorded it as done.
"""

import http.server
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_store  # noqa: E402


def _write(path, size):
    with open(path, "wb") as f:
        f.write(b"\0" * size)


class TooShort(unittest.TestCase):
    def test_rule(self):
        self.assertTrue(core._too_short(50, 100))
        self.assertTrue(core._too_short(98, 100))
        self.assertFalse(core._too_short(99, 100))         # 1 % tolerance (as before)
        self.assertFalse(core._too_short(100, 100))
        self.assertFalse(core._too_short(10, 0))           # size unknown: no check
        self.assertFalse(core._too_short(10, None))


class Aria2Result(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "clip.mp4")

    def status(self, total, done):
        return {"totalLength": str(total), "completedLength": str(done),
                "files": [{"path": self.path}]}

    def test_complete_file_is_returned(self):
        _write(self.path, 1000)
        self.assertEqual(core._aria2_result_path(self.status(1000, 1000), self.dir, "clip.mp4"),
                         self.path)

    def test_short_file_is_removed_and_reported(self):
        _write(self.path, 300)
        _write(self.path + ".aria2", 10)
        with self.assertRaisesRegex(RuntimeError, "incomplete download"):
            core._aria2_result_path(self.status(1000, 300), self.dir, "clip.mp4")
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(self.path + ".aria2"))

    def test_unknown_total_is_accepted(self):
        _write(self.path, 300)
        self.assertEqual(core._aria2_result_path(self.status(0, 300), self.dir, "clip.mp4"),
                         self.path)

    def test_missing_files_list_uses_the_requested_name(self):
        _write(self.path, 10)
        self.assertEqual(core._aria2_result_path({}, self.dir, "clip.mp4"), self.path)


class DiscardAria2Partial(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "clip.mp4")

    def test_aria2_partial_is_removed(self):
        _write(self.path, 300)
        _write(self.path + ".aria2", 10)
        self.assertTrue(core._discard_aria2_partial(self.path))
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(self.path + ".aria2"))

    def test_file_without_control_file_is_kept(self):
        # Not aria2's own partial file (e.g. a finished file the user has): never touch it
        _write(self.path, 300)
        self.assertFalse(core._discard_aria2_partial(self.path))
        self.assertTrue(os.path.exists(self.path))


class CheckedResult(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "clip.mp4")

    def test_left_over_aria2_partial_is_never_finished(self):
        # Size unknown (typical for a direct link), but aria2's control file is still there
        _write(self.path, 300)
        _write(self.path + ".aria2", 10)
        with self.assertRaisesRegex(RuntimeError, "incomplete download"):
            core._checked_result({"filepath": self.path})
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(os.path.exists(self.path + ".aria2"))

    def test_plain_file_without_known_size_is_accepted(self):
        _write(self.path, 300)
        self.assertEqual(core._checked_result({"filepath": self.path}), self.path)

    def test_known_size_rule_unchanged(self):
        _write(self.path, 300)
        with self.assertRaisesRegex(RuntimeError, "incomplete download"):
            core._checked_result({"filepath": self.path, "filesize": 1000})


SIZE = 12 * 1024 * 1024


class _NoRange(http.server.BaseHTTPRequestHandler):
    """A server without Range support: always the whole file, about 3 MB/s."""
    def log_message(self, *a):
        pass

    def _head(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(SIZE))
        self.end_headers()

    def do_HEAD(self):
        self._head()

    def do_GET(self):
        self._head()
        chunk, sent = b"\0" * 65536, 0
        try:
            while sent < SIZE:
                self.wfile.write(chunk)
                sent += len(chunk)
                time.sleep(0.02)
        except OSError:
            pass


@unittest.skipUnless(core.ARIA2, "aria2c is not installed")
class PauseResumeWithoutRange(unittest.TestCase):
    """The B3 reproduction, end to end with real aria2 (desktop)."""

    def test_never_recorded_done_with_a_short_file(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _NoRange)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        store = vdl_store.Store(os.path.join(out, "h.db"))
        self.addCleanup(store.close)
        url = f"http://127.0.0.1:{srv.server_address[1]}/clip.mp4"
        finished = []

        def manager():
            return core.DownloadManager(out, store=store, on_finish=lambda j: finished.append(1),
                                        on_log=lambda m: None)

        m = manager()
        m.start([url])
        job = None
        for _ in range(100):
            time.sleep(0.1)
            if m.all_jobs and m.all_jobs[0].downloaded > 2_000_000:
                job = m.all_jobs[0]
                break
        self.assertIsNotNone(job, "the download did not start")
        self.assertEqual(job.method, "aria2-file")
        m.pause_job(job)
        for _ in range(200):
            if finished:
                break
            time.sleep(0.1)
        self.assertEqual(store.get(job.item_id)["state"], vdl_store.PAUSED)

        finished.clear()
        manager().start([dict(store.get(job.item_id))])
        for _ in range(600):
            if finished:
                break
            time.sleep(0.1)
        item = store.get(job.item_id)
        self.assertEqual(item["state"], vdl_store.DONE)
        self.assertEqual(os.path.getsize(item["file_path"]), SIZE)
        self.assertFalse(os.path.exists(item["file_path"] + ".aria2"))


if __name__ == "__main__":
    unittest.main()
