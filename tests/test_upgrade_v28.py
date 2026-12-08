"""
v2.9.0 WP1: upgrade and rollback safety of the history database.

- A history written by the RELEASED 2.8.0 code (tests/legacy) is opened by the
  current code: every row of every table stays identical.
- ROLLBACK: a history the current code has used (new downloads, Spaces,
  playback, subtitles, removals) is opened again by the released 2.8.0 code
  without any error and with everything visible.

v3.0 Phase 2 (the Plan, approved milestone) is the first schema change since
2.7.0: schema 3 -> 4 adds ONE table, plan_items, and nothing else. So:
- opening a 2.8.0 / 2.9.0 history now migrates it, but only by adding
  plan_items (seeded with the part-watched video, today's Continue
  Watching): every row of every v2.8.0 table is still identical, and the
  copy vdl.db.bak-v3 is exactly the history as it was;
- rolling back to 2.8.0/2.9.0 code after the upgrade is refused by their
  "newer schema" guard (the file is left untouched) - on Android a lower
  version can't be installed over a newer one anyway. The released code still
  reads the history the current code used, through the bak-v3 copy (what a
  person restoring by hand would use), which is what the rollback test
  checks now.
(v2.7.0's store is byte-identical to 2.8.0's, so this covers 2.7.0 too; older
schemas are covered by test_migration_safety.py and test_v27_store.py.)
Offline.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import v28_fixture  # noqa: E402
import vdl_store as current  # noqa: E402

FROZEN_SHA256 = "3f4be7ae3d9dd1f492766cd503cffb258978aa8881eb8cb3b1fce2dfbc87c36c"
PLAN_TABLE = "plan_items"                      # v3.0 Phase 2: the only addition to schema 3


def without_plan(dump):
    """A dump of a schema-4 history as schema 3 would have it: no plan_items table/index."""
    return {"user_version": 3 if dump["user_version"] == 4 else dump["user_version"],
            "tables": {k: v for k, v in dump["tables"].items() if k != PLAN_TABLE},
            "schema": [sql for sql in dump["schema"] if PLAN_TABLE not in sql]}


class FrozenCopy(unittest.TestCase):
    def test_frozen_store_is_the_released_one(self):
        with open(os.path.join(HERE, "legacy", "vdl_store_v280.py"), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), FROZEN_SHA256)

    def test_frozen_store_matches_the_v2_8_0_tag(self):
        try:
            released = subprocess.run(["git", "show", "v2.8.0:vdl_store.py"], cwd=os.path.dirname(HERE),
                                      capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        self.assertEqual(hashlib.sha256(released).hexdigest(), FROZEN_SHA256)


class UpgradeFrom28(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "data", "vdl.db")
        self.media = os.path.join(self.tmp, "media")
        self.ids = v28_fixture.build(self.db, self.media)
        self.before = v28_fixture.dump(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fixture_is_a_real_v28_history(self):
        self.assertEqual(self.before["user_version"], 3)
        counts = {k: len(v) for k, v in self.before["tables"].items()}
        self.assertEqual(counts["items"], 8)
        self.assertEqual(counts["spaces"], 5)
        self.assertEqual(counts["space_items"], 3)
        self.assertEqual(counts["playback"], 2)
        self.assertEqual(counts["subtitles"], 2)
        self.assertEqual(counts["removed_files"], 1)

    def test_current_code_only_adds_the_plan_table(self):
        self.assertEqual(current.SCHEMA_VERSION, 4, "v3.0 Phase 2: schema 4 (plan_items) only")
        files_before = set(os.listdir(os.path.dirname(self.db)))
        s = current.Store(self.db)
        self.assertEqual(s.schema_version, 4)
        s.close()
        after = v28_fixture.dump(self.db)
        self.assertEqual(after["user_version"], 4)
        self.assertEqual(without_plan(after), self.before)              # every v2.8.0 row identical
        self.assertEqual(set(after["tables"]) - set(self.before["tables"]), {PLAN_TABLE})
        (seeded,) = after["tables"][PLAN_TABLE]                           # the part-watched video only
        self.assertEqual(seeded[0], self.ids["video"])
        self.assertIsNotNone(seeded[2])                                    # started (Continue)
        self.assertIsNone(seeded[3])                                       # not done
        new_files = set(os.listdir(os.path.dirname(self.db))) - files_before
        self.assertIn("vdl.db.bak-v3", new_files)
        self.assertEqual(v28_fixture.dump(self.db + ".bak-v3"), self.before)    # the copy is the old history

    def test_app_start_sequence_keeps_everything(self):
        """What VDL does at start-up: open, recover(), check_files()."""
        s = current.Store(self.db)
        self.assertEqual(s.recover(), [])
        self.assertEqual(s.check_files(), [])
        lib = {i["title"] for i in s.library()}
        self.assertEqual(lib, {"Serengeti migration", "Taarab live", "Ubuntu ISO", "Gone video"})
        self.assertEqual(s.get(self.ids["paused"])["state"], current.PAUSED)
        self.assertEqual(s.get(self.ids["paused"])["bytes_done"], 5_000_000)
        self.assertEqual(s.get(self.ids["failed"])["error"], "HTTP Error 403: Forbidden")
        self.assertEqual([p["id"] for p in s.pending()], [self.ids["pending"]])
        cw = s.continue_watching()
        self.assertEqual([c["id"] for c in cw], [self.ids["video"]])
        self.assertEqual(s.get_playback(self.ids["video"])["position_ms"], 125_000)
        spaces = {sp["name"] for sp in s.spaces()}
        self.assertEqual(spaces, {"Learning", "Work", "Entertainment", "Personal", "Safari trips"})
        self.assertEqual(len(s.item_spaces(self.ids["video"])), 2)
        subs = sorted(((x["kind"], x["language"] or "", x["match"]) for x in s.item_subtitles(self.ids["video"])))
        self.assertEqual(subs, [("file", "", "hidden"), ("file", "sw", "exact")])
        self.assertEqual(len(s.hidden_subtitle_paths()), 1)
        self.assertEqual(len(s.removed_paths()), 1)
        self.assertEqual(s.get_setting("fixture"), {"made_by": "v2.8.0 store", "version": 1})
        self.assertEqual([c["id"] for c in s.plan_continue()], [self.ids["video"]])   # (same list)
        s.close()
        self.assertEqual(without_plan(v28_fixture.dump(self.db)), self.before)

    def test_released_v280_refuses_the_newer_schema_and_leaves_it_alone(self):
        current.Store(self.db).close()
        upgraded = v28_fixture.dump(self.db)
        old = v28_fixture.legacy_store()
        with self.assertRaises(Exception) as cm:
            old.Store(self.db)
        self.assertIn("newer", str(cm.exception))
        self.assertEqual(v28_fixture.dump(self.db), upgraded)

    def test_rollback_released_v280_reads_history_used_by_current_code(self):
        s = current.Store(self.db)
        s.recover()
        s.check_files()
        new = s.create_item("https://example.com/new.mp4", state=current.QUEUED, title="New in 2.9")
        s.transition(new, current.STARTING)
        s.transition(new, current.DOWNLOADING)
        s.transition(new, current.DONE, file_path=os.path.join(self.media, "Serengeti migration.mp4"),
                     category="Video", bytes_total=4096)
        space = s.create_space("Made in 2.9")
        s.add_to_space(new, space)
        s.save_playback(new, 90_000, 600_000)
        s.add_subtitle(new, os.path.join(self.media, "new.sw.srt"), "file", language="sw")
        s.transition(self.ids["paused"], current.QUEUED)
        s.remove_from_library(self.ids["audio"])
        s.set_setting("after", 29)
        s.close()
        # (v3.0 Phase 2) what the current code wrote, as schema 3, is what 2.8.0 reads:
        # the history minus plan_items - written here into a schema-3 copy
        rollback = os.path.join(self.tmp, "rollback", "vdl.db")
        os.makedirs(os.path.dirname(rollback))
        shutil.copy2(self.db, rollback)
        import sqlite3
        conn = sqlite3.connect(rollback)
        conn.execute("DROP TABLE plan_items")
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
        conn.close()

        old = v28_fixture.legacy_store()
        r = old.Store(rollback)                        # must not raise
        try:
            self.assertEqual(r.schema_version, 3)
            r.recover()
            titles = {i["title"] for i in r.library()}
            self.assertIn("New in 2.9", titles)
            self.assertNotIn("Taarab live", titles)
            self.assertIn("Made in 2.9", {sp["name"] for sp in r.spaces()})
            self.assertIn(new, [c["id"] for c in r.continue_watching()])
            self.assertEqual(len(r.item_subtitles(new)), 1)
            self.assertEqual(r.get(self.ids["paused"])["state"], old.QUEUED)
            self.assertEqual(r.get_setting("after"), 29)
            self.assertEqual(len(r.removed_paths()), 2)
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()
