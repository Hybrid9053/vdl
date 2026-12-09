"""
v3.0 Phase 1: Library backup (export) and restore (import) - vdl_backup.py.

* export writes one checked ZIP (manifest.json, library.json, README.txt)
  with every table, a copy of settings.json, counts and a checksum, and says
  what is NOT included; a failed export leaves no file behind;
* restore only adds: existing rows are never removed or changed, a copy of
  the database is saved first, everything goes in one transaction (all or
  nothing), duplicates are skipped (restoring twice adds nothing),
  interrupted downloads come back as failed, missing files as missing,
  entries removed after the backup stay removed, Spaces merge by name, a
  saved playback position is never replaced;
* damaged, foreign, newer, oversized and inconsistent backups are refused
  before anything is touched;
* "Find older downloads" never offers the backup folder as a download.
"""

import copy
import errno
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import vdl_backup  # noqa: E402
import vdl_legacy  # noqa: E402
import vdl_store  # noqa: E402
from vdl_backup import BackupError  # noqa: E402


def table_rows(store, table):
    return store.snapshot()[table]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.media = os.path.join(self.dir, "Download", "VDL")
        os.makedirs(self.media)
        self.src = vdl_store.Store(os.path.join(self.dir, "a", "vdl.db"))
        self.settings = os.path.join(self.dir, "a", "settings.json")
        with open(self.settings, "w") as f:
            json.dump({"settings": {"quality": "Best available", "wifi_only": True}}, f)

    def tearDown(self):
        for s in getattr(self, "_stores", []):
            s.close()
        self.src.close()
        self.tmp.cleanup()

    def store(self, name):
        n = len(getattr(self, "_stores", []))
        s = vdl_store.Store(os.path.join(self.dir, f"{name}{n}", "vdl.db"))
        self._stores = getattr(self, "_stores", []) + [s]
        return s

    def media_file(self, name, data=b"x" * 1000):
        path = os.path.join(self.media, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def fill(self, store=None):
        """A Library with every kind of row."""
        s = store or self.src
        video = self.media_file("Serengeti [abc123].mp4")
        song = self.media_file("Taarab live.m4a")
        gone = os.path.join(self.media, "Gone video.mp4")            # never existed here
        ids = {}
        ids["video"] = s.create_item("https://www.youtube.com/watch?v=abc123", state=vdl_store.DONE,
                                     title="Serengeti", file_path=video, category="Video", kind="video",
                                     bytes_total=1000, site="Youtube", source_key="Youtube:abc123",
                                     meta={"format": "mp4"}, library_thumb="/old/thumbs/1.jpg")
        ids["song"] = s.create_item("https://example.com/taarab", state=vdl_store.DONE, title="Taarab live",
                                    file_path=song, category="Audio", kind="audio", bytes_total=1000)
        ids["gone"] = s.create_item("https://example.com/gone", state=vdl_store.DONE, title="Gone video",
                                    file_path=gone, category="Video")
        ids["failed"] = s.create_item("https://example.com/broken", state=vdl_store.QUEUED, title="Broken")
        s.transition(ids["failed"], vdl_store.FAILED, error="HTTP 404", error_kind="permanent")
        ids["paused"] = s.create_item("https://example.com/big", state=vdl_store.QUEUED, title="Big file",
                                      bytes_done=500, bytes_total=9000)
        s.transition(ids["paused"], vdl_store.PAUSED)
        ids["pending"] = s.create_item("https://example.com/later", state=vdl_store.PENDING, title="Later")
        learning = next(sp["id"] for sp in s.spaces() if sp["name"] == "Learning")
        trips = s.create_space("Trips")
        s.add_to_space(ids["video"], learning)
        s.add_to_space(ids["video"], trips)
        s.add_to_space(ids["song"], trips)
        s.save_playback(ids["video"], 60000, 600000, subtitle="sw")
        s.add_subtitle(ids["video"], video[:-4] + ".en.srt", "uploader", language="en", fmt="srt")
        s.hide_subtitle(ids["video"], video[:-4] + ".mine.srt")
        removed = s.create_item("https://example.com/old", state=vdl_store.DONE, file_path=self.media_file("old.mp4"))
        s.remove_from_library(removed)
        s.set_setting("kept", {"a": 1})
        return ids

    def export(self, store=None, folder=None, settings=None, now=None):
        return vdl_backup.export_library(store or self.src, folder or os.path.join(self.media, "VDL backups"),
                                         settings or self.settings, "3.0.0-test", "linux", now=now)


class Export(Base):
    def test_one_checked_zip_with_everything(self):
        self.fill()
        result = self.export()
        path = result["path"]
        self.assertEqual(os.path.dirname(path), os.path.join(self.media, "VDL backups"))
        self.assertRegex(os.path.basename(path), r"^VDL-library-\d{4}-\d\d-\d\d-\d{6}\.zip$")
        self.assertEqual(os.listdir(os.path.dirname(path)), [os.path.basename(path)])   # no .tmp left
        with zipfile.ZipFile(path) as z:
            self.assertEqual(sorted(z.namelist()), ["README.txt", "library.json", "manifest.json"])
            manifest = json.loads(z.read("manifest.json"))
            payload = z.read("library.json")
            readme = z.read("README.txt").decode()
        library = json.loads(payload)
        self.assertEqual(manifest["format"], "vdl-library-backup")
        self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(manifest["schema_version"], vdl_store.SCHEMA_VERSION)
        self.assertEqual(manifest["app_version"], "3.0.0-test")
        self.assertEqual(manifest["library_json"]["sha256"], hashlib.sha256(payload).hexdigest())
        snap = self.src.snapshot()
        self.assertEqual(library["tables"], json.loads(json.dumps(snap)))      # every row, exactly
        self.assertEqual(manifest["counts"], {t: len(r) for t, r in snap.items()})
        self.assertEqual(library["settings_json"]["settings"]["wifi_only"], True)
        self.assertEqual(manifest["settings"], "included")
        self.assertTrue(any("downloaded files themselves" in x for x in manifest["not_included"]))
        self.assertIn("Not included", readme)
        self.assertIn("downloaded files themselves", readme)
        self.assertEqual(result["counts"]["items"], 6)      # (the removed entry is no item any more)

    def test_settings_problems_are_stated_not_hidden(self):
        os.remove(self.settings)
        self.assertEqual(self.export()["manifest"]["settings"], "none saved yet")
        with open(self.settings, "w") as f:
            f.write("{broken")
        result = self.export(now=time.time() + 5)
        self.assertIn("not valid JSON", result["manifest"]["settings"])
        backup = vdl_backup.read_backup(result["path"])
        self.assertEqual(backup["settings_json"], {"unparsed_settings_json": "{broken"})

    def test_two_backups_in_the_same_second_both_kept(self):
        now = time.time()
        a, b = self.export(now=now)["path"], self.export(now=now)["path"]
        self.assertNotEqual(a, b)
        self.assertTrue(os.path.exists(a) and os.path.exists(b))

    def test_a_failed_export_leaves_nothing(self):
        blocker = os.path.join(self.dir, "not-a-folder")
        open(blocker, "w").close()
        with self.assertRaises(BackupError):
            self.export(folder=os.path.join(blocker, "VDL backups"))
        folder = os.path.join(self.dir, "out")
        with mock.patch("zipfile.ZipFile.writestr", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(BackupError) as e:
                self.export(folder=folder)
        self.assertEqual(e.exception.code, "no-space")
        self.assertEqual(os.listdir(folder), [])

    def test_the_backup_is_on_disk_before_and_after_the_rename(self):
        # Audit L2 / Phase 1 note: a hard kill or power loss right after "backed up"
        # must not leave an empty or missing backup.
        if not os.path.isdir("/proc/self/fd"):
            self.skipTest("needs /proc to name the synced files")
        steps, real_fsync, real_replace = [], os.fsync, os.replace

        def fsync(fd):
            steps.append(("fsync", os.readlink(f"/proc/self/fd/{fd}")))
            return real_fsync(fd)

        def replace(a, b):
            steps.append(("replace", a))
            return real_replace(a, b)

        with mock.patch("os.fsync", fsync), mock.patch("os.replace", replace):
            path = self.export()["path"]
        self.assertEqual(steps, [("fsync", path + ".tmp"), ("replace", path + ".tmp"),
                                 ("fsync", os.path.dirname(path))])
        vdl_backup.read_backup(path)                                # still a complete backup

    def test_a_disk_that_cannot_sync_still_gets_its_backup(self):
        real_fsync = os.fsync
        for code in (errno.EINVAL, errno.ENOTSUP):
            with self.subTest(errno=code):
                def fsync(fd, code=code):
                    raise OSError(code, os.strerror(code))
                with mock.patch("os.fsync", fsync):
                    path = self.export(now=time.time() + code)["path"]
                self.assertIs(os.fsync, real_fsync)
                vdl_backup.read_backup(path)

    def test_a_write_error_found_by_the_sync_fails_the_export_and_leaves_nothing(self):
        folder = os.path.join(self.dir, "out")
        with mock.patch("os.fsync", side_effect=OSError(errno.EIO, "I/O error")):
            with self.assertRaises(BackupError):
                self.export(folder=folder)
        self.assertEqual(os.listdir(folder), [])

    def test_export_changes_nothing(self):
        self.fill()
        before = self.src.snapshot()
        self.export()
        self.assertEqual(self.src.snapshot(), before)

    def test_list_backups_newest_first(self):
        folder = os.path.join(self.media, "VDL backups")
        a = self.export(now=time.time() - 100)["path"]
        b = self.export(now=time.time())["path"]
        os.utime(a, (time.time() - 100, time.time() - 100))
        open(os.path.join(folder, "notes.txt"), "w").close()
        self.assertEqual([x["path"] for x in vdl_backup.list_backups(folder)], [b, a])
        self.assertEqual(vdl_backup.list_backups(os.path.join(self.dir, "nowhere")), [])


class Restore(Base):
    def roundtrip(self, dest=None):
        ids = self.fill()
        path = self.export()["path"]
        dest = dest or self.store("b")
        backup = vdl_backup.read_backup(path)
        return ids, dest, backup, vdl_backup.restore(dest, backup)

    def test_into_an_empty_library(self):
        ids, dest, backup, result = self.roundtrip()
        self.assertEqual(result["added"], 6)
        items = {i["title"]: i for i in dest.list_items()}
        self.assertEqual(set(items), {"Serengeti", "Taarab live", "Gone video", "Broken", "Big file", "Later"})
        self.assertEqual(items["Serengeti"]["state"], vdl_store.DONE)
        self.assertEqual(items["Serengeti"]["meta"], {"format": "mp4"})
        self.assertIsNone(items["Serengeti"]["library_thumb"])            # pictures are made again
        self.assertEqual(items["Gone video"]["state"], vdl_store.MISSING)  # file not on this device
        self.assertEqual(items["Broken"]["state"], vdl_store.FAILED)
        self.assertEqual(items["Big file"]["state"], vdl_store.FAILED)     # never starts by itself
        self.assertEqual(items["Big file"]["error"], vdl_backup.RESTORED_MESSAGE)
        self.assertEqual(items["Later"]["state"], vdl_store.PENDING)
        self.assertFalse(dest.list_items(states=vdl_store.ACTIVE_STATES))
        self.assertEqual(result["missing_files"], 1)
        self.assertEqual(result["interrupted"], 1)
        # history kept, plus one "restored" event
        src_events = self.src.events(ids["video"])
        new_events = dest.events(items["Serengeti"]["id"])
        self.assertEqual([e["to_state"] for e in new_events[:-1]], [e["to_state"] for e in src_events])
        self.assertEqual(new_events[-1]["detail"], "restored from a backup")
        # Spaces by name, memberships, playback, subtitles, removed files, stored settings
        spaces = {sp["name"]: sp for sp in dest.spaces()}
        self.assertEqual(spaces["Trips"]["count"], 2)
        self.assertEqual(spaces["Learning"]["count"], 1)
        self.assertEqual(len([n for n in spaces if n == "Learning"]), 1)
        self.assertEqual(dest.get_playback(items["Serengeti"]["id"])["position_ms"], 60000)
        subs = dest.item_subtitles(items["Serengeti"]["id"])
        self.assertEqual(sorted(s["match"] for s in subs), ["exact", "hidden"])
        self.assertEqual(dest.removed_paths(), self.src.removed_paths())
        self.assertEqual(dest.get_setting("kept"), {"a": 1})
        self.assertEqual(result["spaces_added"], 1)                       # Trips (Learning merged)

    def test_restoring_twice_adds_nothing(self):
        _, dest, backup, _ = self.roundtrip()
        before = dest.snapshot()
        again = vdl_backup.restore(dest, backup)
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["already"], 6)
        after = dest.snapshot()
        after["events"], before["events"] = len(after["events"]), len(before["events"])
        self.assertEqual(after, before)

    def test_existing_library_is_never_changed(self):
        self.fill()
        path = self.export()["path"]
        dest = self.store("b")
        mine = dest.create_item("https://example.com/mine", state=vdl_store.DONE, title="Mine",
                                file_path=self.media_file("mine.mp4"))
        dest.save_playback(mine, 30000, 100000)
        dest.set_setting("kept", "mine")
        before = dest.snapshot()
        vdl_backup.restore(dest, vdl_backup.read_backup(path))
        after = dest.snapshot()
        for table, rows in before.items():
            for row in rows:
                self.assertIn(row, after[table], f"{table} row changed or removed")
        self.assertEqual(dest.get_setting("kept"), "mine")

    def test_same_file_is_a_duplicate_and_its_spaces_merge_onto_it(self):
        ids = self.fill()
        path = self.export()["path"]
        dest = self.store("b")
        video = self.src.get(ids["video"])["file_path"]
        mine = dest.create_item("file://" + video, state=vdl_store.DONE, title="My copy", file_path=video)
        dest.save_playback(mine, 120000, 600000)
        result = vdl_backup.restore(dest, vdl_backup.read_backup(path))
        self.assertEqual([i["title"] for i in dest.list_items() if i["file_path"] == video], ["My copy"])
        self.assertEqual(dest.get_playback(mine)["position_ms"], 120000)        # never replaced
        trips = next(sp for sp in dest.spaces() if sp["name"] == "Trips")
        self.assertIn(trips["id"], dest.item_spaces(mine))
        self.assertGreaterEqual(result["already"], 1)

    def test_link_already_downloading_is_not_added_again(self):
        self.fill()
        path = self.export()["path"]
        dest = self.store("b")
        dest.create_item("https://example.com/big", state=vdl_store.QUEUED, title="Now")
        dest.create_item("https://example.com/later", state=vdl_store.PENDING, title="Collected")
        vdl_backup.restore(dest, vdl_backup.read_backup(path))
        titles = [i["title"] for i in dest.list_items()]
        self.assertNotIn("Big file", titles)
        self.assertNotIn("Later", titles)

    def test_removed_after_the_backup_stays_removed(self):
        ids = self.fill()
        path = self.export(now=time.time() - 60)["path"]
        dest = self.store("b")
        video = self.src.get(ids["video"])["file_path"]
        gone = dest.create_item("file://" + video, state=vdl_store.DONE, file_path=video)
        dest.remove_from_library(gone)
        result = vdl_backup.restore(dest, vdl_backup.read_backup(path))
        self.assertEqual(result["removed_since"], 1)
        self.assertNotIn(video, [i["file_path"] for i in dest.list_items()])

    def test_a_copy_is_saved_first(self):
        dest = self.store("b")
        dest.create_item("https://example.com/mine", state=vdl_store.DONE, title="Mine")
        self.fill()
        result = vdl_backup.restore(dest, vdl_backup.read_backup(self.export()["path"]))
        copy_path = result["safety_copy"]
        self.assertTrue(os.path.basename(copy_path).startswith("vdl.db.before-restore-"))
        conn = sqlite3.connect(copy_path)
        try:
            self.assertEqual(conn.execute("SELECT title FROM items").fetchall(), [("Mine",)])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], vdl_store.SCHEMA_VERSION)
        finally:
            conn.close()

    def test_no_copy_no_restore(self):
        self.fill()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        before = dest.snapshot()
        with mock.patch.object(dest, "copy_to", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(BackupError) as e:
                vdl_backup.restore(dest, backup)
        self.assertEqual(e.exception.code, "no-space")
        self.assertEqual(dest.snapshot(), before)

    def test_all_or_nothing(self):
        self.fill()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        before = dest.snapshot()
        real = vdl_backup._merge

        def fails_half_way(conn, backup, now, **kw):
            real(conn, backup, now, **kw)               # every row added ...
            raise sqlite3.OperationalError("database or disk is full")   # ... then a failure
        with mock.patch.object(vdl_backup, "_merge", fails_half_way):
            with self.assertRaises(BackupError):
                vdl_backup.restore(dest, backup)
        self.assertEqual(dest.snapshot(), before)
        dest.create_item("https://example.com/after", state=vdl_store.QUEUED)   # store still usable

    def test_plan_matches_restore_and_changes_nothing(self):
        self.fill()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        before = dest.snapshot()
        plan = vdl_backup.plan_restore(dest, backup, now=1000.0)
        self.assertEqual(dest.snapshot(), before)
        result = vdl_backup.restore(dest, backup, now=1000.0)
        result.pop("safety_copy")
        self.assertEqual(plan, result)

    def test_restored_file_found_again_when_it_exists(self):
        ids = self.fill()
        path = self.export()["path"]
        gone = self.src.get(ids["gone"])["file_path"]
        self.media_file(os.path.basename(gone))            # the file is back on this device
        dest = self.store("b")
        vdl_backup.restore(dest, vdl_backup.read_backup(path))
        self.assertEqual(next(i for i in dest.list_items() if i["title"] == "Gone video")["state"],
                         vdl_store.DONE)

    def test_whatever_vdl_stored_comes_back(self):
        # SQLite keeps numbers as given (a size a site reported as 1234.5, a float
        # duration, odd text): VDL's own backup must never be refused for it.
        item = self.src.create_item("https://example.com/odd", state=vdl_store.QUEUED, title="Odd \u0000 é 🎬",
                                    bytes_total=1234.5, duration_s=61.25, resumable=1)
        self.src.transition(item, vdl_store.FAILED, error="x" * 900)
        with self.src._lock, self.src._conn:
            self.src._conn.execute("UPDATE items SET bytes_done = 99.5, attempts = 2.0 WHERE id = ?", (item,))
        path = self.export()["path"]
        dest = self.store("b")
        vdl_backup.restore(dest, vdl_backup.read_backup(path))
        (back,) = dest.list_items()
        self.assertEqual((back["bytes_total"], back["bytes_done"], back["title"]), (1234.5, 99.5, "Odd \u0000 é 🎬"))

    def test_store_reopens_cleanly_after_restore(self):
        _, dest, _, _ = self.roundtrip()
        path = dest.path
        dest.close()
        again = vdl_store.Store(path)
        try:
            self.assertEqual(len(again.library()), 3)
            self.assertEqual(again.schema_version, vdl_store.SCHEMA_VERSION)
        finally:
            again.close()


class Refused(Base):
    """Damaged, foreign, newer and oversized backups are refused before anything changes."""

    def setUp(self):
        super().setUp()
        self.fill()
        self.good = self.export()["path"]
        with zipfile.ZipFile(self.good) as z:
            self.manifest = json.loads(z.read("manifest.json"))
            self.library = json.loads(z.read("library.json"))

    def write(self, manifest=None, library=None, raw_library=None, members=None, fix_checksum=True):
        manifest = copy.deepcopy(self.manifest if manifest is None else manifest)
        library = self.library if library is None else library
        payload = raw_library if raw_library is not None else json.dumps(library).encode()
        if fix_checksum and isinstance(manifest, dict) and "library_json" in manifest:
            manifest["library_json"] = {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}
        path = os.path.join(self.dir, "test.zip")
        with zipfile.ZipFile(path, "w") as z:
            for name, data in (members or {"manifest.json": json.dumps(manifest), "library.json": payload}).items():
                z.writestr(name, data)
        return path

    def refused(self, path, code):
        dest = self.store("b")
        before = dest.snapshot()
        with self.assertRaises(BackupError) as e:
            backup = vdl_backup.read_backup(path)
            vdl_backup.restore(dest, backup)
        self.assertEqual(e.exception.code, code, e.exception.detail)
        self.assertEqual(dest.snapshot(), before)
        self.assertFalse([n for n in os.listdir(os.path.dirname(dest.path)) if "before-restore" in n])
        return e.exception

    def test_the_good_one_is_accepted(self):
        vdl_backup.read_backup(self.write())

    def test_not_a_zip(self):
        path = os.path.join(self.dir, "x.zip")
        with open(path, "wb") as f:
            f.write(b"hello, not a zip" * 10)
        self.refused(path, "not-zip")

    def test_truncated_file(self):
        with open(self.good, "rb") as f:
            data = f.read()
        path = os.path.join(self.dir, "cut.zip")
        with open(path, "wb") as f:
            f.write(data[:len(data) // 2])
        with self.assertRaises(BackupError) as e:
            vdl_backup.read_backup(path)
        self.assertIn(e.exception.code, ("not-zip", "damaged"))

    def test_missing_file(self):
        self.refused(os.path.join(self.dir, "nowhere.zip"), "unreadable")

    def test_some_other_zip(self):
        self.refused(self.write(members={"photo.jpg": b"\xff\xd8"}), "not-vdl")
        self.refused(self.write(manifest={"format": "something-else"}), "not-vdl")

    def test_library_json_changed_after_export(self):
        tampered = copy.deepcopy(self.library)
        tampered["tables"]["items"][0]["title"] = "changed"
        self.refused(self.write(library=tampered, fix_checksum=False), "damaged")

    def test_broken_json(self):
        self.refused(self.write(members={"manifest.json": "{nope", "library.json": "{}"}), "damaged")
        self.refused(self.write(raw_library=b"{not json"), "damaged")

    def test_newer_format_or_schema(self):
        newer = dict(self.manifest, format_version=2)
        self.refused(self.write(manifest=newer), "newer")
        lib = dict(self.library, schema_version=vdl_store.SCHEMA_VERSION + 1)
        self.refused(self.write(library=lib), "newer")

    def test_bad_format_version(self):
        for bad in (0, "1", True, None):
            with self.subTest(format_version=bad):
                self.refused(self.write(manifest=dict(self.manifest, format_version=bad)), "damaged")

    def test_unknown_or_missing_column(self):
        lib = copy.deepcopy(self.library)
        lib["tables"]["items"][0]["future_column"] = 1
        self.refused(self.write(library=lib), "damaged")
        lib = copy.deepcopy(self.library)
        del lib["tables"]["spaces"][0]["sort"]
        self.refused(self.write(library=lib), "damaged")

    def test_wrong_kind_of_value(self):
        for table, col, value in (("items", "bytes_done", "lots"), ("items", "id", True), ("items", "id", 1.5),
                                  ("items", "created_at", None), ("spaces", "name", 5),
                                  ("playback", "item_id", 2.0)):
            with self.subTest(table=table, col=col):
                lib = copy.deepcopy(self.library)
                lib["tables"][table][0][col] = value
                self.refused(self.write(library=lib), "damaged")

    def test_unknown_state(self):
        lib = copy.deepcopy(self.library)
        lib["tables"]["items"][0]["state"] = "exploded"
        self.refused(self.write(library=lib), "damaged")

    def test_reference_to_a_missing_row(self):
        lib = copy.deepcopy(self.library)
        lib["tables"]["playback"][0]["item_id"] = 99999
        self.refused(self.write(library=lib), "damaged")
        lib = copy.deepcopy(self.library)
        lib["tables"]["space_items"][0]["space_id"] = 99999
        self.refused(self.write(library=lib), "damaged")

    def test_missing_table_or_count_mismatch(self):
        lib = copy.deepcopy(self.library)
        del lib["tables"]["subtitles"]
        self.refused(self.write(library=lib), "damaged")
        lib = copy.deepcopy(self.library)
        lib["tables"]["removed_files"] = []
        self.refused(self.write(library=lib), "damaged")      # manifest still counts 1

    def test_too_large(self):
        with mock.patch.object(vdl_backup, "MAX_BACKUP_BYTES", 100):
            self.refused(self.good, "too-large")
        with mock.patch.object(vdl_backup, "MAX_JSON_BYTES", 100):
            self.refused(self.good, "too-large")

    def test_zip_bomb_is_not_unpacked(self):
        big = io.BytesIO()
        with zipfile.ZipFile(big, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(self.manifest))
            z.writestr("library.json", b"0" * (3 * 1024 * 1024))
        path = os.path.join(self.dir, "bomb.zip")
        with open(path, "wb") as f:
            f.write(big.getvalue())
        with mock.patch.object(vdl_backup, "MAX_JSON_BYTES", 1024 * 1024):
            self.refused(path, "too-large")


class OlderDownloadsSkipBackups(Base):
    def test_backup_folder_is_not_a_download(self):
        self.export()
        self.media_file("song.mp3")
        found = vdl_legacy.scan([self.media]).found
        self.assertEqual([e["title"] for e in found], ["song"])

    def test_same_folder_name_everywhere(self):
        self.assertEqual(vdl_legacy.BACKUP_FOLDER, vdl_backup.BACKUP_FOLDER)
        self.assertEqual(vdl_store.Store.BACKUP_TABLES, vdl_backup.TABLES)


if __name__ == "__main__":
    unittest.main()
