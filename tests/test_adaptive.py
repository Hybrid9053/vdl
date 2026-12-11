"""Step 3 (Adaptive): error classification, automatic retry, waiting for the network,
Wi-Fi only, storage, and the Scheduler that starts waiting downloads again. Offline."""

import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_net  # noqa: E402
import vdl_store as st  # noqa: E402


class FakeNet:
    def __init__(self, online=True, metered=False):
        self.state = vdl_net.NetState(online, metered)

    def __call__(self, max_age=None):
        return self.state

    def set(self, online, metered=False):
        self.state = vdl_net.NetState(online, metered)


class Classify(unittest.TestCase):
    CASES = {
        "permanent": ["[youtube] abc: Video unavailable", "Private video. Sign in if you've been granted access",
                      "Unsupported URL: https://example.com", "HTTP Error 404: Not Found",
                      "This video has been removed by the uploader", "no video found at this link",
                      "Sign in to confirm your age", "Requested format is not available"],
        "storage": ["not enough storage: need 300 MB, only 20 MB free", "[Errno 28] No space left on device"],
        "network": ["<urlopen error [Errno -3] Temporary failure in name resolution>",
                    "[Errno 101] Network is unreachable", "Failed to resolve 'www.youtube.com'",
                    "getaddrinfo failed"],
        "transient": ["The read operation timed out", "HTTP Error 503: Service Unavailable",
                      "HTTP Error 429: Too Many Requests", "HTTP Error 403: Forbidden",
                      "Connection reset by peer", "IncompleteRead(1000 bytes read)", "", None,
                      "unexpected error: KeyError('x')"],
        "user": [core.PLAYLIST_OFF_MESSAGE],
    }

    def test_table(self):
        for kind, messages in self.CASES.items():
            for msg in messages:
                self.assertEqual(core.classify_error(msg), kind, msg)


class EngineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = st.Store(os.path.join(self.tmp.name, "vdl.db"))
        self.net = FakeNet()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def manager(self, process, **kw):
        """A real DownloadManager whose download step is `process(m, job)`.
        The real _process (checks, error handling, history) runs around it;
        the fake download is plugged in where torrents are downloaded."""
        kw.setdefault("auto_retry", True)
        m = core.DownloadManager(self.tmp.name, archive=False, store=self.store, network=self.net, **kw)

        def download(job):
            process(m, job)
            return job.filepath
        m._download_torrent = download
        real_process = m._process

        def as_torrent(job):
            job.torrent = True
            real_process(job)
        m._process = as_torrent
        return m

    @staticmethod
    def fail_with(message):
        def process(m, job):
            raise RuntimeError(message)
        return process

    @staticmethod
    def succeed(m, job):
        job.filepath = __file__


class Decisions(EngineCase):
    def test_temporary_error_waits_and_is_retried(self):
        job = self.manager(self.fail_with("HTTP Error 503: Service Unavailable")).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.attempts), (core.RETRY_WAIT, 1))
        self.assertAlmostEqual(job.next_attempt_at - time.time(), core.RETRY_DELAYS[0], delta=2)
        item = self.store.get(job.item_id)
        self.assertEqual((item["state"], item["error_kind"], item["attempts"]), (st.RETRY_WAIT, "transient", 1))
        self.assertIn("503", item["error"])
        self.assertTrue(job.status_text().startswith("Trying again in "))

    def test_permanent_error_is_not_retried(self):
        job = self.manager(self.fail_with("Video unavailable")).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.FAILED)
        self.assertEqual(self.store.get(job.item_id)["error_kind"], "permanent")

    def test_no_connection_waits_without_using_attempts(self):
        self.net.set(False)
        job = self.manager(self.fail_with("The read operation timed out")).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.attempts), (core.WAITING_NETWORK, 0))
        self.assertEqual(self.store.get(job.item_id)["error_kind"], "network")
        self.assertEqual(job.status_text(), core.WAIT_NETWORK_TEXT + " - continues by itself")

    def test_dns_failure_waits_for_network(self):
        job = self.manager(self.fail_with("[Errno -3] Temporary failure in name resolution")).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.WAITING_NETWORK)

    def test_offline_before_starting(self):
        self.net.set(False)
        started = []
        job = self.manager(lambda m, j: started.append(1)).run(["https://a/1"])[0]
        self.assertEqual((job.status, started), (core.WAITING_NETWORK, []))

    def test_wifi_only_on_mobile_data(self):
        self.net.set(True, metered=True)
        job = self.manager(self.succeed, wifi_only=True).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.wait_reason), (core.WAITING_NETWORK, core.WAIT_WIFI_TEXT))
        self.net.set(True, metered=True)
        job = self.manager(self.succeed, wifi_only=False).run(["https://a/2"])[0]
        self.assertEqual(job.status, core.DONE)

    def test_switch_to_mobile_data_while_downloading_stops_and_waits(self):
        def process(m, job):
            m._check_network_while_downloading(job)     # on Wi-Fi: carries on
            self.assertFalse(job.stop_requested)
            self.net.set(True, metered=True)
            job._net_checked = 0
            m._check_network_while_downloading(job)
            if m._stopped(job):
                raise core.DownloadCancelled("stopped")
        job = self.manager(process, wifi_only=True).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.wait_reason), (core.WAITING_NETWORK, core.WAIT_WIFI_TEXT))

    def test_failed_probe_while_data_flows_does_not_stop(self):
        # Desktop: a busy torrent can make the connection probe time out. Data
        # still arriving means the connection works - carry on.
        def process(m, job):
            m._check_network_while_downloading(job)
            self.net.set(False)
            for got in (1_000_000, 2_000_000):
                job.downloaded = got
                job._net_checked = 0
                m._check_network_while_downloading(job)
                self.assertFalse(job.stop_requested)
        job = self.manager(process, wifi_only=True).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.DONE)

    def test_offline_and_no_data_stops_and_waits(self):
        def process(m, job):
            m._check_network_while_downloading(job)     # remembers 0 bytes
            self.net.set(False)
            job._net_checked = 0
            m._check_network_while_downloading(job)     # still 0 bytes: really offline
            if m._stopped(job):
                raise core.DownloadCancelled("stopped")
        job = self.manager(process, wifi_only=True).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.wait_reason), (core.WAITING_NETWORK, core.WAIT_NETWORK_TEXT))

    def test_mobile_data_stops_even_while_data_flows(self):
        def process(m, job):
            m._check_network_while_downloading(job)
            self.net.set(True, metered=True)
            job.downloaded = 5_000_000
            job._net_checked = 0
            m._check_network_while_downloading(job)
            if m._stopped(job):
                raise core.DownloadCancelled("stopped")
        job = self.manager(process, wifi_only=True).run(["https://a/1"])[0]
        self.assertEqual((job.status, job.wait_reason), (core.WAITING_NETWORK, core.WAIT_WIFI_TEXT))

    def test_storage_full_pauses_with_reason(self):
        job = self.manager(self.fail_with("not enough storage: need 300 MB, only 20 MB free")).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.PAUSED)
        self.assertIn("free up space", job.status_text())
        item = self.store.get(job.item_id)
        self.assertEqual((item["state"], item["error_kind"]), (st.PAUSED, "user"))
        restored = core.Job.from_item(item)
        self.assertEqual(restored.status_text(), job.status_text())

    def test_disk_full_os_error(self):
        def process(m, job):
            raise OSError(28, "No space left on device")
        job = self.manager(process).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.PAUSED)

    def test_low_storage_before_starting(self):
        usage = mock.Mock(free=10 * 1024 * 1024)
        with mock.patch.object(core.shutil, "disk_usage", return_value=usage):
            job = self.manager(self.succeed).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.PAUSED)
        self.assertIn("storage is almost full", job.pause_reason)

    def test_gives_up_after_the_last_retry(self):
        i = self.store.create_item("https://a/1", state=st.RETRY_WAIT, attempts=core.MAX_AUTO_RETRIES,
                                   next_attempt_at=0)
        job = self.manager(self.fail_with("HTTP Error 500")).run([self.store.get(i)])[0]
        self.assertEqual(job.status, core.FAILED)
        self.assertIn(f"(tried {core.MAX_AUTO_RETRIES + 1} times)", job.error)

    def test_command_line_without_auto_retry_fails_as_before(self):
        job = self.manager(self.fail_with("HTTP Error 503"), auto_retry=False).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.FAILED)

    def test_success_clears_the_error_and_attempts(self):
        i = self.store.create_item("https://a/1", state=st.RETRY_WAIT, attempts=2, error="HTTP Error 503",
                                   next_attempt_at=0)
        job = self.manager(self.succeed).run([self.store.get(i)])[0]
        item = self.store.get(i)
        self.assertEqual((job.status, item["state"], item["error"], item["attempts"]),
                         (core.DONE, st.DONE, None, 0))

    def test_failure_while_finalizing_can_be_retried(self):
        def process(m, job):
            job.downloaded, job.total = 5, 5
            m.on_update(job)
            job.status = core.MERGING
            m.on_update(job)
            raise RuntimeError("muxer would have stopped already")
        job = self.manager(process).run(["https://a/1"])[0]
        self.assertEqual((job.status, self.store.get(job.item_id)["state"]), (core.RETRY_WAIT, st.RETRY_WAIT))


class SchedulerTests(EngineCase):
    def test_retry_chain_until_success(self):
        calls = []

        def process(m, job):
            calls.append(job.attempts)
            if len(calls) < 3:
                raise RuntimeError("HTTP Error 503")
            job.filepath = __file__
        submitted = []
        sched = core.Scheduler(self.store, submitted.extend, network=self.net)
        job = self.manager(process).run(["https://a/1"])[0]
        self.assertEqual(sched.run_once(), [])                       # not due yet
        self.assertEqual(sched.waiting, 1)
        for n in range(2):
            ready = sched.run_once(now=time.time() + 3600)
            self.assertEqual([i["id"] for i in ready], [job.item_id])
            job = self.manager(process).run(ready)[0]
        self.assertEqual(job.status, core.DONE)
        self.assertEqual(calls, [0, 1, 2])
        events = [(e["to_state"], e["detail"]) for e in self.store.events(job.item_id)]
        self.assertIn((st.QUEUED, "automatic retry"), events)

    def test_waiting_network_starts_when_the_connection_is_back(self):
        self.net.set(False)
        job = self.manager(self.succeed).run(["https://a/1"])[0]
        sched = core.Scheduler(self.store, lambda items: None, network=self.net)
        self.assertEqual(sched.run_once(), [])
        self.net.set(True)
        ready = sched.run_once()
        self.assertEqual([i["id"] for i in ready], [job.item_id])
        job = self.manager(self.succeed).run(ready)[0]
        self.assertEqual(job.status, core.DONE)
        self.assertIn((st.QUEUED, "connection is back"),
                      [(e["to_state"], e["detail"]) for e in self.store.events(job.item_id)])

    def test_wifi_only_waits_on_mobile_data(self):
        i = self.store.create_item("https://a/1", state=st.WAITING_NETWORK)
        self.net.set(True, metered=True)
        wifi_only = [True]
        sched = core.Scheduler(self.store, lambda items: None, network=self.net, wifi_only=lambda: wifi_only[0])
        self.assertEqual(sched.run_once(), [])
        wifi_only[0] = False                                       # user turned Wi-Fi only off
        self.assertEqual([x["id"] for x in sched.run_once()], [i])

    def test_items_already_downloading_are_not_submitted_twice(self):
        self.store.create_item("https://a/busy", state=st.RETRY_WAIT, next_attempt_at=0)
        with core._ACTIVE_LOCK:
            core._ACTIVE_URLS.add("https://a/busy")
        try:
            sched = core.Scheduler(self.store, lambda items: None, network=self.net)
            self.assertEqual(sched.run_once(), [])
        finally:
            with core._ACTIVE_LOCK:
                core._ACTIVE_URLS.discard("https://a/busy")

    def test_scheduler_thread_runs_and_stops(self):
        self.store.create_item("https://a/1", state=st.RETRY_WAIT, next_attempt_at=0)
        got = threading.Event()
        sched = core.Scheduler(self.store, lambda items: got.set(), network=self.net, interval=0.05).start()
        self.assertTrue(got.wait(5))
        sched.stop()

    def test_a_broken_submit_does_not_kill_the_scheduler(self):
        self.store.create_item("https://a/1", state=st.RETRY_WAIT, next_attempt_at=0)

        def boom(items):
            raise RuntimeError("UI not ready")
        self.assertEqual(core.Scheduler(self.store, boom, network=self.net).run_once(), [])



class CompleteFiles(unittest.TestCase):
    def test_short_file_is_deleted_and_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "v.mp4")
            with open(path, "wb") as f:
                f.write(b"x" * 500)
            result = {"requested_downloads": [{"filepath": path, "filesize": 1000}]}
            with self.assertRaises(RuntimeError) as ctx:
                core._checked_result(result)
            self.assertIn("incomplete download", str(ctx.exception))
            self.assertEqual(core.classify_error(str(ctx.exception)), "transient")
            self.assertFalse(os.path.exists(path))

    def test_complete_or_unknown_size_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "v.mp4")
            with open(path, "wb") as f:
                f.write(b"x" * 1000)
            self.assertEqual(core._checked_result({"requested_downloads": [{"filepath": path, "filesize": 1000}]}), path)
            self.assertEqual(core._checked_result({"requested_downloads": [{"filepath": path}]}), path)
            self.assertEqual(core._checked_result(
                {"requested_downloads": [{"filepath": path, "filesize": 9999}]}, verify=False), path)

    def test_missing_pieces_stop_the_download(self):
        m = core.DownloadManager(tempfile.gettempdir(), archive=False)
        self.assertIs(m._base_opts(core.Job(1, "https://a/1"))["skip_unavailable_fragments"], False)


class RestoredStates(unittest.TestCase):
    def test_restored_waiting_items(self):
        job = core.Job.from_item({"id": 1, "url": "u", "state": st.WAITING_NETWORK, "error": core.WAIT_WIFI_TEXT})
        self.assertEqual(job.status_text(), core.WAIT_WIFI_TEXT + " - continues by itself")
        job = core.Job.from_item({"id": 2, "url": "u", "state": st.RETRY_WAIT, "attempts": 2,
                                  "next_attempt_at": time.time() + 125, "error": "HTTP Error 503"})
        self.assertRegex(job.status_text(), r"^Trying again in 2m\d+s \(attempt 3 of 4\): HTTP Error 503$")


class Network(unittest.TestCase):
    def test_net_state_allows(self):
        self.assertTrue(vdl_net.NetState(True, False).allows(True))
        self.assertFalse(vdl_net.NetState(True, True).allows(True))
        self.assertTrue(vdl_net.NetState(True, True).allows(False))
        self.assertFalse(vdl_net.NetState(False).allows(False))

    def test_desktop_probe_offline_and_cache(self):
        with mock.patch.object(vdl_net.socket, "create_connection", side_effect=OSError("down")):
            vdl_net._cache = (0.0, None)
            self.assertFalse(vdl_net.network_state().online)
        with mock.patch.object(vdl_net.socket, "create_connection") as conn:
            self.assertFalse(vdl_net.network_state().online)         # cached
            self.assertTrue(vdl_net.network_state(max_age=0).online)
            conn.assert_called()
        vdl_net._cache = (0.0, None)


if __name__ == "__main__":
    unittest.main()
