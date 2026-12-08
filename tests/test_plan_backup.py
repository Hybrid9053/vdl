"""
v3.0 Phase 2: the Plan in Library backups (vdl_backup.py, format_version 1).

* a new backup holds plan_items (schema 4) and restoring it brings the Plan
  back - Continue, Up next and Done;
* a backup made before the Plan (schema 3, v3.0 Phase 1) has no plan_items
  and is still restored - as an empty Plan; a schema-3 backup that does
  have plan_items, or a schema-4 one without it, is damaged;
* Plan rows are checked like every other row (columns, kinds, references);
* restore only adds: a Plan entry that exists is never changed, it is all
  or nothing, and the Library rows are not damaged;
* backups never contain media files.
"""

import copy
import json
import os
import sys
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import test_backup  # noqa: E402  (its helpers; imported as a module so its tests don't run twice)
import vdl_backup  # noqa: E402
import vdl_store  # noqa: E402
from vdl_plan import CONTINUE, DONE, UP_NEXT  # noqa: E402


class PlanBase(test_backup.Base):
    def fill_plan(self, store=None):
        s = store or self.src
        ids = self.fill(s)
        s.plan_add(ids["song"])                     # Up next
        s.plan_add(ids["pending"])                  # a link kept for later (Collect "Later")
        s.plan_mark_done(ids["gone"])               # Done (its file isn't here)
        # ids["video"] is part-watched (fill saved 60 s of 600 s): Continue
        return ids


class NewBackups(PlanBase):
    def test_a_new_backup_holds_the_plan(self):
        ids = self.fill_plan()
        out = self.export()
        self.assertEqual(out["manifest"]["schema_version"], 4)
        self.assertEqual(out["manifest"]["format_version"], 1)          # unchanged format
        self.assertEqual(out["counts"]["plan_items"], 4)
        with zipfile.ZipFile(out["path"]) as z:
            self.assertEqual(sorted(z.namelist()), ["README.txt", "library.json", "manifest.json"])  # no media
            self.assertIn("4 entries of your Plan", z.read("README.txt").decode())
            rows = json.loads(z.read("library.json"))["tables"]["plan_items"]
        self.assertEqual({r["item_id"] for r in rows}, {ids["video"], ids["song"], ids["pending"], ids["gone"]})

    def test_restore_brings_the_plan_back(self):
        self.fill_plan()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        stats = vdl_backup.restore(dest, backup)
        self.assertEqual(stats["plan_added"], 4)
        by_title = {e["title"]: e for e in dest.plan_entries()}
        sections = {t: dest.plan_section(e["id"]) for t, e in by_title.items()}
        self.assertEqual(sections, {"Serengeti": CONTINUE, "Taarab live": UP_NEXT, "Later": UP_NEXT,
                                    "Gone video": DONE})
        self.assertEqual(by_title["Serengeti"]["position_ms"], 60000)

    def test_restoring_twice_adds_nothing(self):
        self.fill_plan()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        vdl_backup.restore(dest, backup)
        before = dest.snapshot()
        again = vdl_backup.plan_restore(dest, backup)
        self.assertEqual((again["added"], again["plan_added"]), (0, 0))
        vdl_backup.restore(dest, backup)
        self.assertEqual(dest.snapshot(), before)

    def test_an_existing_plan_entry_is_never_changed(self):
        ids = self.fill_plan()
        backup = vdl_backup.read_backup(self.export()["path"])
        # the same Library on this device, where the song is Done instead of Up next
        self.src.plan_mark_done(ids["song"])
        mine = self.src.plan_get(ids["song"])
        before = {t: rows for t, rows in self.src.snapshot().items()}
        stats = vdl_backup.restore(self.src, backup)
        self.assertEqual(stats["added"], 0)
        self.assertEqual(stats["plan_added"], 0)
        self.assertEqual(self.src.plan_get(ids["song"]), mine)
        self.assertEqual(self.src.snapshot(), before)

    def test_plan_rows_merge_onto_an_entry_that_is_already_here(self):
        ids = self.fill_plan()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        same = dest.create_item("https://example.com/taarab", state=vdl_store.DONE, title="Taarab live",
                                file_path=self.src.get(ids["song"])["file_path"], category="Audio")
        stats = vdl_backup.restore(dest, backup)
        self.assertEqual(dest.plan_section(same), UP_NEXT)               # the existing entry joins the Plan
        self.assertEqual(stats["already"], 1)
        self.assertEqual(len([e for e in dest.plan_entries() if e["title"] == "Taarab live"]), 1)

    def test_all_or_nothing(self):
        self.fill_plan()
        backup = vdl_backup.read_backup(self.export()["path"])
        dest = self.store("b")
        mine = dest.create_item("https://example.com/mine", state=vdl_store.DONE, title="Mine",
                                file_path=self.media_file("mine.mp4"))
        dest.plan_add(mine)
        before = dest.snapshot()
        real = vdl_backup._merge

        def fails_at_the_plan(conn, backup, now, **kw):
            real(conn, backup, now, **kw)                     # everything added, the Plan last ...
            raise RuntimeError("disk full while adding the Plan")   # ... then it fails
        with mock.patch.object(vdl_backup, "_merge", fails_at_the_plan):
            with self.assertRaises(vdl_backup.BackupError):
                vdl_backup.restore(dest, backup)
        self.assertEqual(dest.snapshot(), before)                       # Library and Plan untouched


class Schema3Backups(PlanBase):
    """Backups made by v3.0 Phase 1 (schema 3): no plan_items."""

    def schema3(self, keep_plan=False):
        self.fill_plan()
        path = self.export()["path"]
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
            library = json.loads(z.read("library.json"))
        library["schema_version"] = manifest["schema_version"] = 3
        if not keep_plan:
            del library["tables"]["plan_items"]
            del manifest["counts"]["plan_items"]
        return manifest, library

    def write(self, manifest, library):
        self.manifest, self.library = manifest, library
        return test_backup.Refused.write(self)

    def test_a_schema_3_backup_restores_as_an_empty_plan(self):
        backup = vdl_backup.read_backup(self.write(*self.schema3()))
        self.assertEqual(backup["tables"]["plan_items"], [])
        dest = self.store("b")
        stats = vdl_backup.restore(dest, backup)
        self.assertEqual(stats["added"], 6)
        self.assertEqual(stats["plan_added"], 0)
        self.assertEqual(stats["playback_added"], 1)
        # the part-watched video still has its position, so it is in Continue as soon as it is played;
        # the Plan itself was not in that backup
        self.assertEqual(dest.planned_ids(), set())

    def test_a_schema_3_backup_with_plan_items_is_damaged(self):
        manifest, library = self.schema3(keep_plan=True)
        with self.assertRaises(vdl_backup.BackupError) as e:
            vdl_backup.read_backup(self.write(manifest, library))
        self.assertEqual(e.exception.code, "damaged")

    def test_a_schema_4_backup_without_plan_items_is_damaged(self):
        manifest, library = self.schema3()
        library["schema_version"] = manifest["schema_version"] = 4
        with self.assertRaises(vdl_backup.BackupError) as e:
            vdl_backup.read_backup(self.write(manifest, library))
        self.assertEqual(e.exception.code, "damaged")


class RefusedPlanRows(test_backup.Base):
    """Plan rows are checked like the other rows; a refused backup changes nothing."""
    write = test_backup.Refused.write
    refused = test_backup.Refused.refused

    def setUp(self):
        super().setUp()
        self.fill()
        self.good = self.export()["path"]
        with zipfile.ZipFile(self.good) as z:
            self.manifest = json.loads(z.read("manifest.json"))
            self.library = json.loads(z.read("library.json"))

    def test_unknown_or_missing_plan_column(self):
        self.src.plan_add(next(r["id"] for r in self.src.snapshot()["items"]))
        self.good = self.export()["path"]
        with zipfile.ZipFile(self.good) as z:
            self.manifest = json.loads(z.read("manifest.json"))
            self.library = json.loads(z.read("library.json"))
        lib = copy.deepcopy(self.library)
        lib["tables"]["plan_items"][0]["priority"] = 1
        self.refused(self.write(library=lib), "damaged")
        lib = copy.deepcopy(self.library)
        del lib["tables"]["plan_items"][0]["done_at"]
        self.refused(self.write(library=lib), "damaged")

    def test_wrong_kind_of_value(self):
        lib = copy.deepcopy(self.library)
        lib["tables"]["plan_items"] = [{"item_id": lib["tables"]["items"][0]["id"], "added_at": "yesterday",
                                        "started_at": None, "done_at": None}]
        manifest = copy.deepcopy(self.manifest)
        manifest["counts"]["plan_items"] = 1
        self.refused(self.write(manifest=manifest, library=lib), "damaged")

    def test_times_that_are_not_dates(self):
        # (audit finding: a done_at of 1e20 was restored and the Plan screen then failed on every visit)
        item_id = self.library["tables"]["items"][0]["id"]
        for col, value in (("done_at", 1e20), ("added_at", -5.0), ("started_at", float("inf")),
                           ("added_at", float("nan"))):
            with self.subTest(col=col, value=value):
                row = {"item_id": item_id, "added_at": 1.0, "started_at": None, "done_at": None}
                row[col] = value
                lib = copy.deepcopy(self.library)
                lib["tables"]["plan_items"] = [row]
                manifest = copy.deepcopy(self.manifest)
                manifest["counts"]["plan_items"] = 1
                e = self.refused(self.write(manifest=manifest, library=lib), "damaged")
                self.assertIn(col, e.detail)

    def test_a_plan_row_for_a_missing_download(self):
        lib = copy.deepcopy(self.library)
        lib["tables"]["plan_items"] = [{"item_id": 987654, "added_at": 1.0, "started_at": None, "done_at": None}]
        manifest = copy.deepcopy(self.manifest)
        manifest["counts"]["plan_items"] = 1
        e = self.refused(self.write(manifest=manifest, library=lib), "damaged")
        self.assertIn("plan_items", e.detail)


if __name__ == "__main__":
    unittest.main()
