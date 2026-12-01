"""Tests for the history database (vdl_store) and its use by the engine. Offline."""

import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_store as st  # noqa: E402


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "vdl.db")
        self.store = st.Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def reopen(self):
        self.store.close()
        self.store = st.Store(self.path)
        return self.store


class Schema(StoreCase):
    def test_new_database_has_current_schema(self):
        self.assertEqual(self.store.schema_version, st.SCHEMA_VERSION)
        conn = sqlite3.connect(self.path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"items", "events", "settings"} <= tables)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        conn.close()

    def test_newer_schema_is_refused(self):
        self.store.close()
        conn = sqlite3.connect(self.path)
        conn.execute(f"PRAGMA user_version = {st.SCHEMA_VERSION + 1}")
        conn.commit()
        conn.close()
        with self.assertRaises(st.StoreError):
            st.Store(self.path)
        self.store = st.Store(os.path.join(self.tmp.name, "other.db"))

    def test_migration_keeps_a_copy_and_data(self):
        item = self.store.create_item("https://a/1", title="Kept")
        self.store.close()

        def add_column(conn):
            conn.execute("ALTER TABLE items ADD COLUMN rating INTEGER")
        saved = list(st.MIGRATIONS)
        st.MIGRATIONS.append(add_column)
        st.SCHEMA_VERSION = len(st.MIGRATIONS)
        try:
            self.store = st.Store(self.path)
            self.assertEqual(self.store.schema_version, len(saved) + 1)
            self.assertEqual(self.store.get(item)["title"], "Kept")
            self.assertIn("rating", self.store.get(item))
            self.assertTrue(os.path.exists(self.path + f".bak-v{len(saved)}"))
        finally:
            st.MIGRATIONS[:] = saved
            st.SCHEMA_VERSION = len(saved)
            self.store.close()
            self.store = st.Store(os.path.join(self.tmp.name, "fresh.db"))

    def test_damaged_file_is_set_aside_and_history_starts_fresh(self):
        self.store.close()
        for suffix in ("-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                os.remove(self.path + suffix)
        with open(self.path, "wb") as f:
            f.write(b"this is not a database" * 100)
        self.store = st.Store(self.path)
        self.assertIsNotNone(self.store.reset_reason)
        self.assertEqual(self.store.count(), 0)
        self.assertTrue(any(n.startswith("vdl.db.corrupt-") for n in os.listdir(self.tmp.name)))

    def test_second_process_cannot_open_the_same_history(self):
        if st.fcntl is None:
            self.skipTest("no file locking on this platform")
        with self.assertRaises(st.StoreLocked):
            st.Store(self.path)

    def test_unknown_field_is_rejected(self):
        with self.assertRaises(st.StoreError):
            self.store.create_item("https://a/1", colour="red")


class Items(StoreCase):
    def test_create_get_and_survive_reopen(self):
        i = self.store.create_item("https://a/1", title="One", quality="720", meta={"size": 5})
        self.reopen()
        item = self.store.get(i)
        self.assertEqual((item["url"], item["title"], item["quality"], item["state"]),
                         ("https://a/1", "One", "720", st.QUEUED))
        self.assertEqual(item["meta"], {"size": 5})

    def test_list_newest_first_and_by_state(self):
        a = self.store.create_item("https://a/1")
        b = self.store.create_item("https://a/2")
        self.store.transition(b, st.STARTING)
        self.assertEqual([x["id"] for x in self.store.list_items()], [b, a])
        self.assertEqual([x["id"] for x in self.store.list_items(newest_first=False)], [a, b])
        self.assertEqual([x["id"] for x in self.store.list_items(states=[st.QUEUED])], [a])
        self.assertEqual(len(self.store.list_items(limit=1)), 1)

    def test_ids_are_never_reused(self):
        a = self.store.create_item("https://a/1")
        self.store.delete(a)
        self.assertGreater(self.store.create_item("https://a/2"), a)

    def test_delete_removes_events_too(self):
        i = self.store.create_item("https://a/1")
        self.store.delete(i)
        self.assertIsNone(self.store.get(i))
        self.assertEqual(self.store.events(i), [])

    def test_settings_round_trip(self):
        self.store.set_setting("quality", "720")
        self.store.set_setting("quality", {"v": [1, 2]})
        self.reopen()
        self.assertEqual(self.store.get_setting("quality"), {"v": [1, 2]})
        self.assertEqual(self.store.get_setting("missing", 3), 3)


class Transitions(StoreCase):
    def item_in(self, state):
        """A fresh item in `state` (created there directly; that path is not under test)."""
        return self.store.create_item(f"https://a/{time.time_ns()}", state=state)

    def test_every_allowed_and_forbidden_transition(self):
        for old in st.STATES:
            for new in st.STATES:
                if old == new:
                    continue
                i = self.item_in(old)
                if new in st.ALLOWED.get(old, ()):
                    self.assertEqual(self.store.transition(i, new), old)
                    self.assertEqual(self.store.get(i)["state"], new)
                else:
                    with self.assertRaises(st.InvalidTransition, msg=f"{old} -> {new}"):
                        self.store.transition(i, new)
                    self.assertEqual(self.store.get(i)["state"], old)

    def test_final_states_cannot_become_running_without_requeue(self):
        for final in (st.DONE, st.FAILED, st.CANCELLED, st.SKIPPED):
            self.assertNotIn(st.DOWNLOADING, st.ALLOWED[final])

    def test_events_record_every_change(self):
        i = self.store.create_item("https://a/1")
        self.store.transition(i, st.STARTING)
        self.store.transition(i, st.DOWNLOADING, bytes_done=10)
        self.store.transition(i, st.DOWNLOADING, bytes_done=20)        # progress only
        self.store.transition(i, st.FAILED, detail="HTTP 500", error="server error")
        ev = self.store.events(i)
        self.assertEqual([(e["from_state"], e["to_state"]) for e in ev],
                         [(None, st.QUEUED), (st.QUEUED, st.STARTING),
                          (st.STARTING, st.DOWNLOADING), (st.DOWNLOADING, st.FAILED)])
        self.assertEqual(ev[-1]["detail"], "HTTP 500")
        item = self.store.get(i)
        self.assertEqual((item["bytes_done"], item["error"]), (20, "server error"))
        self.assertIsNotNone(item["finished_at"])

    def test_requeue_clears_finished_time(self):
        i = self.store.create_item("https://a/1", state=st.FAILED)
        self.store.transition(i, st.QUEUED)
        self.assertIsNone(self.store.get(i)["finished_at"])


class DuplicateLinks(StoreCase):
    def test_normalize_url(self):
        n = st.normalize_url
        self.assertEqual(n(" https://YouTube.com/watch?v=abc&si=xyz#t=1 "),
                         "https://youtube.com/watch?v=abc")
        self.assertEqual(n("https://a.com/x?utm_source=t&id=2&fbclid=1"), "https://a.com/x?id=2")
        self.assertEqual(n("https://a.com/Path/Case"), "https://a.com/Path/Case")
        self.assertEqual(n("magnet:?xt=urn:btih:ABCDEF&dn=x"), n("magnet:?dn=y&xt=urn:btih:abcdef"))

    def test_one_active_item_per_link(self):
        self.store.create_item("https://a.com/v?id=1&utm_source=x")
        with self.assertRaises(st.DuplicateActive):
            self.store.create_item("https://A.com/v?id=1")
        self.assertIsNotNone(self.store.find_active("https://a.com/v?id=1"))

    def test_link_can_be_added_again_once_finished(self):
        i = self.store.create_item("https://a/1")
        self.store.transition(i, st.STARTING)
        self.store.transition(i, st.DONE)
        self.assertIsNone(self.store.find_active("https://a/1"))
        self.store.create_item("https://a/1")

    def test_requeueing_while_another_is_active_is_refused(self):
        old = self.store.create_item("https://a/1", state=st.FAILED)
        self.store.create_item("https://a/1")
        with self.assertRaises(st.DuplicateActive):
            self.store.transition(old, st.QUEUED)

    def test_same_video_from_another_link(self):
        i = self.store.create_item("https://youtu.be/abc", source_key=st.source_key("Youtube", "abc"))
        self.store.transition(i, st.STARTING)
        self.store.transition(i, st.DONE)
        self.assertEqual([x["id"] for x in self.store.find_done("Youtube:abc")], [i])
        self.assertEqual(self.store.find_done(None), [])


class Recovery(StoreCase):
    def test_interrupted_items_continue_after_restart(self):
        ids = {s: self.store.create_item(f"https://a/{s}", state=s)
               for s in (st.QUEUED, st.STARTING, st.DOWNLOADING, st.FINALIZING,
                         st.PAUSED, st.DONE, st.FAILED)}
        self.reopen()
        resumed = (st.QUEUED, st.STARTING, st.DOWNLOADING, st.FINALIZING)
        self.assertEqual(self.store.recover(), [ids[s] for s in resumed])   # oldest first
        for s in resumed:
            item = self.store.get(ids[s])
            self.assertEqual((item["state"], item["attempts"]), (st.QUEUED, 1))
            self.assertEqual(self.store.events(ids[s])[-1]["detail"], "continuing after restart")
        self.assertEqual(self.store.get(ids[st.PAUSED])["state"], st.PAUSED)   # user's choice is kept
        self.assertEqual(self.store.get(ids[st.DONE])["state"], st.DONE)

    def test_an_item_that_keeps_getting_interrupted_is_not_continued_forever(self):
        i = self.store.create_item("https://a/crashy", state=st.DOWNLOADING)
        for n in range(st.MAX_AUTO_RESUMES):
            self.assertEqual(self.reopen().recover(), [i])
            self.store.transition(i, st.STARTING)             # it starts again... and VDL dies
        self.assertEqual(self.reopen().recover(), [])
        self.assertEqual(self.store.gave_up, [i])
        item = self.store.get(i)
        self.assertEqual((item["state"], item["error"]), (st.FAILED, st.TOO_MANY_RESTARTS_MESSAGE))

    def test_deleted_files_are_marked_missing_and_found_again(self):
        path = os.path.join(self.tmp.name, "video.mp4")
        with open(path, "wb") as f:
            f.write(b"x")
        i = self.store.create_item("https://a/1", state=st.DONE, file_path=path)
        self.assertEqual(self.store.check_files(), [])
        os.rename(path, path + ".moved")
        self.assertEqual(self.store.check_files(), [i])
        self.assertEqual(self.store.get(i)["state"], st.MISSING)
        os.rename(path + ".moved", path)
        self.store.check_files()
        self.assertEqual(self.store.get(i)["state"], st.DONE)


class Concurrency(StoreCase):
    def test_many_threads_writing_at_once(self):
        errors = []

        def worker(t):
            try:
                for n in range(40):
                    i = self.store.create_item(f"https://a/{t}/{n}")
                    self.store.transition(i, st.STARTING)
                    for b in range(3):
                        self.store.transition(i, st.DOWNLOADING, bytes_done=b)
                    self.store.transition(i, st.DONE)
                    self.store.list_items(limit=5)
            except Exception as e:          # pragma: no cover - reported below
                errors.append(e)
        threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(self.store.count(st.DONE), 320)
        conn = sqlite3.connect(self.path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 320 * 4)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        conn.close()


# ------------------------------------------------------------ engine + history
class EngineHistory(StoreCase):
    def manager(self, process, **kw):
        m = core.DownloadManager(self.tmp.name, archive=False, store=self.store, **kw)
        m._process = lambda job: process(m, job)
        return m

    def test_downloads_are_saved_with_their_details(self):
        video = os.path.join(self.tmp.name, "Clip [abc].mp4")
        with open(video, "wb") as f:
            f.write(b"x" * 1234)

        def process(m, job):
            job.status, job.started = core.WORKING, time.time()
            m.on_update(job)
            job.title, job.site, job.video_id, job.duration = "Clip", "YouTube", "abc", 61.0
            job.extractor = "Youtube"
            job.downloaded, job.total = 600, 1234
            m.on_update(job)
            if job.url.endswith("bad"):
                job.status, job.error = core.FAILED, "video unavailable"
            else:
                job.status, job.filepath = core.DONE, video
            job.finished = time.time()
            m.on_update(job)
        m = self.manager(process)
        m.run(["https://youtu.be/abc", "https://a/bad"])
        items = {i["url"]: i for i in self.reopen().list_items()}
        ok, bad = items["https://youtu.be/abc"], items["https://a/bad"]
        self.assertEqual((ok["state"], ok["title"], ok["site"], ok["source_key"]),
                         (st.DONE, "Clip", "YouTube", "Youtube:abc"))
        self.assertEqual((ok["file_path"], ok["bytes_total"], ok["kind"], ok["category"]),
                         (video, 1234, "video", "Video"))
        self.assertEqual((bad["state"], bad["error"]), (st.FAILED, "video unavailable"))
        self.assertEqual([e["to_state"] for e in self.store.events(ok["id"])],
                         [st.QUEUED, st.STARTING, st.DOWNLOADING, st.DONE])

    def test_progress_is_written_at_most_every_few_seconds(self):
        writes = []
        real_transition = self.store.transition

        def counting(item_id, to_state, **kw):
            writes.append(to_state)
            return real_transition(item_id, to_state, **kw)
        self.store.transition = counting

        def process(m, job):
            job.status = core.WORKING
            for n in range(1, 200):
                job.downloaded, job.total = n, 200
                m.on_update(job)
            job.status = core.DONE
            m.on_update(job)
        self.manager(process).run(["https://a/1"])
        self.assertLess(len(writes), 10)
        item = self.store.list_items()[0]
        self.assertEqual((item["state"], item["bytes_done"]), (st.DONE, 199))

    def test_cancelled_and_queued_items_are_recorded(self):
        def process(m, job):
            job.status = core.WORKING
            m.on_update(job)
            m.cancel_job(m.all_jobs[1])
            job.status = core.DONE
        m = self.manager(process, jobs=1)
        m.run(["https://a/1", "https://a/2"])
        states = {i["url"]: i["state"] for i in self.store.list_items()}
        self.assertEqual(states, {"https://a/1": st.DONE, "https://a/2": st.CANCELLED})

    def test_same_link_written_differently_is_one_download(self):
        def process(m, job):
            job.status = core.WORKING
            time.sleep(0.2)
            job.status = core.DONE
        m = self.manager(process, jobs=2)
        jobs = m.run(["https://a.com/v?id=1", "https://a.com/v?id=1&utm_source=wa"])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.store.count(), 1)
        self.assertFalse(core.is_downloading("https://a.com/v?id=1&utm_source=wa"))

    def test_duplicate_cards_are_not_kept_in_history(self):
        def process(m, job):
            job.status = core.WORKING
            m.on_update(job)
            job.status, job.note = core.SKIPPED, "Already downloading in another card"
        self.manager(process).run(["https://a/1"])
        self.assertEqual(self.store.count(), 0)

    def test_already_downloaded_is_not_a_separate_history_entry(self):
        def process(m, job):
            job.status = core.WORKING
            m.on_update(job)
            job.status = core.SKIPPED                 # e.g. found in the download archive
        self.manager(process).run(["https://a/1"])
        self.assertEqual(self.store.count(), 0)

    def test_unexpected_crash_is_recorded_as_failed(self):
        def process(m, job):
            raise RuntimeError("boom")
        self.manager(process).run(["https://a/1"])
        item = self.store.list_items()[0]
        self.assertEqual(item["state"], st.FAILED)
        self.assertIn("boom", item["error"])

    def test_history_problems_never_stop_downloads(self):
        self.store.close()                       # every database call now fails
        def process(m, job):
            job.status = core.WORKING
            m.on_update(job)
            job.status = core.DONE
        jobs = self.manager(process).run(["https://a/1"])
        self.assertEqual(jobs[0].status, core.DONE)
        self.store = st.Store(os.path.join(self.tmp.name, "again.db"))

    def test_no_store_means_no_history(self):
        m = core.DownloadManager(self.tmp.name, archive=False)
        m._process = lambda job: setattr(job, "status", core.DONE)
        self.assertEqual(m.run(["https://a/1"])[0].item_id, None)


class PauseAndResume(StoreCase):
    def manager(self, process, **kw):
        m = core.DownloadManager(self.tmp.name, archive=False, store=self.store, **kw)
        m._process = lambda job: process(m, job)
        return m

    @staticmethod
    def stoppable(m, job, steps=50, method="ytdlp"):
        """Simulates a download that honours pause/cancel like the real one."""
        job.status, job.started, job.method = core.WORKING, time.time(), method
        m.on_update(job)
        for n in range(job.downloaded or 0, steps):
            if m._stopped(job):
                job.status = m._stop_status(job)
                m.on_update(job)
                return
            job.downloaded, job.total = n + 1, steps
            m.on_update(job)
            time.sleep(0.01)
        job.status = core.DONE
        m.on_update(job)

    def test_pause_keeps_the_item_and_resume_continues_it(self):
        started_at = []

        def process(m, job):
            started_at.append(job.downloaded)
            if len(started_at) == 1:
                threading.Timer(0.15, m.pause_job, args=(job,)).start()
            self.stoppable(m, job)
        m = self.manager(process)
        job = m.run(["https://a/1"])[0]
        self.assertEqual(job.status, core.PAUSED)
        item = self.store.get(job.item_id)
        self.assertEqual((item["state"], item["method"], item["resumable"]), (st.PAUSED, "ytdlp", 1))
        self.assertGreater(item["bytes_done"], 0)
        self.assertTrue(job.status_text().startswith("Paused at "))

        m2 = self.manager(process)
        job2 = m2.run([self.store.get(job.item_id)])[0]       # Resume = the same history item
        self.assertEqual((job2.status, job2.item_id), (core.DONE, job.item_id))
        self.assertEqual(started_at[1], item["bytes_done"])    # continued, not from zero
        self.assertEqual(self.store.count(), 1)
        self.assertEqual([e["to_state"] for e in self.store.events(job.item_id)],
                         [st.QUEUED, st.STARTING, st.DOWNLOADING, st.PAUSED,
                          st.QUEUED, st.STARTING, st.DOWNLOADING, st.DONE])

    def test_pausing_a_queued_download(self):
        def process(m, job):
            if job.idx == 1:
                while len(m.all_jobs) < 2:             # wait until the second one is queued
                    time.sleep(0.01)
                m.pause_job(m.all_jobs[1])
            self.stoppable(m, job, steps=3)
        jobs = self.manager(process, jobs=1).run(["https://a/1", "https://a/2"])
        self.assertEqual([j.status for j in jobs], [core.DONE, core.PAUSED])

    def test_cancel_all_cancels_even_if_pause_was_requested(self):
        def process(m, job):
            job.pause_requested = True
            m.cancel()
            self.stoppable(m, job)
        job = self.manager(process).run(["https://a/1"])[0]
        self.assertEqual(job.status, core.CANCELLED)

    def test_retry_of_a_failed_item_reuses_it_and_resets_attempts(self):
        i = self.store.create_item("https://a/1", state=st.FAILED, attempts=2, quality="720")
        seen = []

        def process(m, job):
            seen.append(job.quality)
            self.stoppable(m, job, steps=2)
        job = self.manager(process).run([self.store.get(i)])[0]
        self.assertEqual((job.item_id, seen), (i, ["720"]))       # the item's own quality
        self.assertEqual((self.store.get(i)["state"], self.store.get(i)["attempts"]), (st.DONE, 0))

    def test_items_recovered_after_restart_continue(self):
        i = self.store.create_item("https://a/1", state=st.DOWNLOADING, bytes_done=20, bytes_total=50)
        self.reopen().recover()
        notes = []

        def process(m, job):
            notes.append((job.note, job.downloaded))
            self.stoppable(m, job)
        job = self.manager(process).run([self.store.get(i)])[0]
        self.assertEqual(notes, [("Continuing after restart...", 20)])
        self.assertEqual(self.store.get(i)["state"], st.DONE)

    def test_resume_while_the_link_is_already_downloading_is_refused(self):
        old = self.store.create_item("https://a/1", state=st.FAILED)
        hold = threading.Event()

        def process(m, job):
            hold.wait(5)
            job.status = core.DONE
        m = self.manager(process)
        m.start(["https://a/1?utm_source=x"])           # same link, new item
        time.sleep(0.2)
        m2 = self.manager(process)
        self.assertEqual(m2.run([self.store.get(old)]), [])
        hold.set()
        self.assertEqual(self.store.get(old)["state"], st.FAILED)

    def test_adding_the_link_of_a_paused_download_resumes_it(self):
        old = self.store.create_item("https://a/1", state=st.PAUSED, bytes_done=5, bytes_total=50)
        job = self.manager(lambda m, j: self.stoppable(m, j)).run(["https://a/1?si=abc"])[0]
        self.assertEqual(job.item_id, old)
        self.assertEqual((self.store.count(), self.store.get(old)["state"]), (1, st.DONE))

    def test_resume_of_an_item_removed_meanwhile_starts_fresh(self):
        i = self.store.create_item("https://a/1", state=st.PAUSED)
        item = self.store.get(i)
        self.store.delete(i)
        job = self.manager(lambda m, j: self.stoppable(m, j, steps=2)).run([item])[0]
        self.assertNotEqual(job.item_id, i)
        self.assertEqual(self.store.get(job.item_id)["state"], st.DONE)

    def test_paused_text_for_a_method_that_cannot_resume(self):
        job = core.Job(1, "https://a/live")
        job.status, job.method = core.PAUSED, "live"
        self.assertEqual(job.status_text(), "Paused - will start again from the beginning")

    def test_restored_paused_item(self):
        job = core.Job.from_item({"id": 1, "url": "u", "state": st.PAUSED, "bytes_done": 25,
                                  "bytes_total": 100, "method": "aria2-file", "quality": "480"})
        self.assertEqual((job.status, job.quality, job.resumable), (core.PAUSED, "480", True))
        self.assertEqual(job.status_text(), "Paused at 25% - tap Resume to continue")


class RestoredJobs(unittest.TestCase):
    def test_job_from_history_item(self):
        item = {"id": 7, "url": "https://a/1", "title": "T", "state": st.FAILED,
                "error": st.INTERRUPTED_MESSAGE, "file_path": None, "created_at": 1.0,
                "started_at": 2.0, "finished_at": 5.0, "bytes_done": 50, "bytes_total": 100}
        job = core.Job.from_item(item, idx=3)
        self.assertEqual((job.idx, job.item_id, job.title, job.status, job.restored),
                         (3, 7, "T", core.FAILED, True))
        self.assertEqual(job.status_text(), "Failed: " + st.INTERRUPTED_MESSAGE)
        self.assertEqual((job.elapsed, job.percent), (3.0, 50.0))

    def test_missing_file_text(self):
        job = core.Job.from_item({"id": 1, "url": "u", "state": st.MISSING})
        self.assertEqual(job.status_text(), "File was deleted or moved")

    def test_classify_file(self):
        self.assertEqual(core.classify_file("/x/a.MP4"), ("video", "Video"))
        self.assertEqual(core.classify_file("/x/a.mp3"), ("audio", "Audio"))
        self.assertEqual(core.classify_file("/x/a.zip"), ("file", "Files"))
        self.assertEqual(core.classify_file("/x/folder", torrent=True), ("torrent", "Torrents"))


if __name__ == "__main__":
    unittest.main()
