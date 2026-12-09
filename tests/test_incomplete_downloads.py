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


class KeepPartialRule(unittest.TestCase):
    """(Phase 3 final audit M2) Which aria2 errors keep the partial file to resume."""

    def err(self, code, done):
        return core.Aria2Error("boom", code=code, completed=done)

    def test_temporary_errors_with_progress_keep_it(self):
        for code in ("2", "5", "6", "19", "29"):      # timeout, too slow, network, DNS, server busy
            with self.subTest(code=code):
                self.assertTrue(core._aria2_keeps_partial(self.err(code, 5_000_000)))

    def test_resume_refused_is_discarded(self):       # the B3 case: aria2 error 8
        self.assertFalse(core._aria2_keeps_partial(self.err("8", 5_000_000)))

    def test_nothing_downloaded_or_other_errors_are_discarded(self):
        self.assertFalse(core._aria2_keeps_partial(self.err("6", 0)))
        for code in ("1", "3", "24", None):           # unknown, not found, auth, no code
            with self.subTest(code=code):
                self.assertFalse(core._aria2_keeps_partial(self.err(code, 5_000_000)))
        self.assertFalse(core._aria2_keeps_partial(RuntimeError("plain")))

    def test_connection_lost_keeps_it(self):
        # (3.0.0 RC finding F1) aria2 1.37 reports a lost connection as error 1 ("unknown");
        # over RPC the message is aria2's last error. Measured with aria2c 1.37:
        for message in ("No URI available.",                                       # desktop, network gone
                        "Failed to establish connection, cause: Connection refused",   # server gone
                        "Failed to connect to the host 10.0.2.2, cause: Network is unreachable",  # Android
                        "Connection reset by peer"):
            with self.subTest(message=message):
                self.assertTrue(core._aria2_keeps_partial(
                    core.Aria2Error(message, code="1", completed=5_000_000)))
                self.assertFalse(core._aria2_keeps_partial(
                    core.Aria2Error(message, code="1", completed=0)))
        # any other error 1 still starts again with the normal downloader
        for message in ("boom", "Size mismatch Expected:100 Actual:90", "", None):
            with self.subTest(message=message):
                self.assertFalse(core._aria2_keeps_partial(
                    core.Aria2Error(message, code="1", completed=5_000_000)))

    def test_still_a_runtime_error(self):             # "File exists" handling and torrents unchanged
        self.assertIsInstance(self.err("16", 0), RuntimeError)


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


class _RangeThenBusy(http.server.BaseHTTPRequestHandler):
    """A server WITH Range support that answers 503 while .busy is set."""
    busy = False
    ranges = []

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", "video/mp4")
        self.end_headers()

    def do_GET(self):
        if type(self).busy:
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end = 0, SIZE - 1
        rng = self.headers.get("Range")
        if rng:
            a, b = rng.split("=")[1].split("-")
            start, end = int(a), (int(b) if b else SIZE - 1)
            type(self).ranges.append(start)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{SIZE}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", "video/mp4")
        self.end_headers()
        left = end - start + 1
        try:
            while left > 0:
                if type(self).busy:
                    return                     # the connection drops mid-transfer
                n = min(65536, left)
                self.wfile.write(b"\0" * n)
                left -= n
                time.sleep(0.2)                # slow (16 connections), so the error comes mid-way
        except OSError:
            pass


@unittest.skipUnless(core.ARIA2, "aria2c is not installed")
class ServerErrorKeepsProgress(unittest.TestCase):
    """(Phase 3 final audit M2) A server error mid-download, server with Range
    support: the partial is kept and the next try continues from it."""

    def test_resumes_after_a_server_error(self):
        _RangeThenBusy.busy, _RangeThenBusy.ranges = False, []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeThenBusy)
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
                                        on_log=logs.append)

        logs = []
        m = manager()
        m.start([url])
        job = None
        for _ in range(150):
            time.sleep(0.1)
            if m.all_jobs and m.all_jobs[0].downloaded > 3_000_000:
                job = m.all_jobs[0]
                break
        self.assertIsNotNone(job, "the download did not start")
        self.assertEqual(job.method, "aria2-file")
        _RangeThenBusy.busy = True
        for _ in range(600):
            if finished:
                break
            time.sleep(0.1)
        item = store.get(job.item_id)
        self.assertIn(item["state"], (vdl_store.FAILED, vdl_store.RETRY_WAIT))
        controls = [f for f in os.listdir(out) if f.endswith(".aria2")]
        self.assertEqual(len(controls), 1, "aria2's control file was removed:\n" + "\n".join(logs[-6:]))
        partial = os.path.join(out, controls[0][:-len(".aria2")])
        self.assertGreater(os.path.getsize(partial), 0)
        self.assertTrue(any("keeping" in line for line in logs))

        _RangeThenBusy.busy, _RangeThenBusy.ranges = False, []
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
        self.assertTrue(_RangeThenBusy.ranges and min(_RangeThenBusy.ranges) > 0,
                        f"started again from the beginning: {_RangeThenBusy.ranges}")


class _RangeThenGone(_RangeThenBusy):
    """The _RangeThenBusy server, but .busy now means the server is gone: open
    connections drop and the server stops listening (connection refused)."""


@unittest.skipUnless(core.ARIA2, "aria2c is not installed")
class ConnectionLostKeepsProgress(unittest.TestCase):
    """(3.0.0 RC finding F1) The server disappears mid-download (as when the
    phone loses its network): aria2 ends with error 1 "No URI available.";
    the partial is kept and the next try continues from it."""

    def serve(self, port=0):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _RangeThenGone)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def test_resumes_after_the_connection_is_lost(self):
        _RangeThenGone.busy, _RangeThenGone.ranges = False, []
        srv = self.serve()
        port = srv.server_address[1]
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        store = vdl_store.Store(os.path.join(out, "h.db"))
        self.addCleanup(store.close)
        url = f"http://127.0.0.1:{port}/clip.mp4"
        finished, logs = [], []

        def manager():
            return core.DownloadManager(out, store=store, on_finish=lambda j: finished.append(1),
                                        on_log=logs.append)

        m = manager()
        m.start([url])
        job = None
        for _ in range(150):
            time.sleep(0.1)
            if m.all_jobs and m.all_jobs[0].downloaded > 3_000_000:
                job = m.all_jobs[0]
                break
        self.assertIsNotNone(job, "the download did not start")
        self.assertEqual(job.method, "aria2-file")
        _RangeThenGone.busy = True                 # open connections drop...
        srv.shutdown()
        srv.server_close()                         # ...and new ones are refused
        for _ in range(900):
            if finished:
                break
            time.sleep(0.1)
        item = store.get(job.item_id)
        self.assertIn(item["state"], (vdl_store.FAILED, vdl_store.RETRY_WAIT))
        controls = [f for f in os.listdir(out) if f.endswith(".aria2")]
        self.assertEqual(len(controls), 1, "aria2's control file was removed:\n" + "\n".join(logs[-6:]))
        partial = os.path.join(out, controls[0][:-len(".aria2")])
        self.assertGreater(os.path.getsize(partial), 0)
        self.assertTrue(any("keeping" in line for line in logs), "\n".join(logs[-6:]))

        _RangeThenGone.busy, _RangeThenGone.ranges = False, []
        srv = self.serve(port)                     # the server is back
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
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
        self.assertTrue(_RangeThenGone.ranges and min(_RangeThenGone.ranges) > 0,
                        f"started again from the beginning: {_RangeThenGone.ranges}")


if __name__ == "__main__":
    unittest.main()
