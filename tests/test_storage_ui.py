"""
v3.0 Phase 1: what the app says and does around backup, restore and deleting
a file (vdl_ctl_storage.StorageMixin), driven through a stand-in Root with a
real history database and real files. Background work runs inline here.
Needs Kivy (imports kivy.app / kivy.clock; no window is opened).
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("KIVY_NO_ARGS", "1")

import vdl_backup  # noqa: E402
import vdl_store  # noqa: E402

vdl_ctl_storage = None


def inline(work, done):
    try:
        result, error = work(), None
    except Exception as e:
        result, error = None, e
    done(result, error)


class FakeIds(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class Label:
    text = ""


def kivy_mixin():
    """Imported when the tests run, not at discovery: importing Kivy replaces sys.stderr,
    and the test runner's report would vanish into Kivy's log (as for test_root_split)."""
    try:
        import vdl_ctl_storage
    except ImportError:                 # (no Kivy: the CI unit-test job without the GUI extras)
        return None
    return vdl_ctl_storage


class Ui(unittest.TestCase):
    def setUp(self):
        global vdl_ctl_storage
        vdl_ctl_storage = kivy_mixin()
        if vdl_ctl_storage is None:
            self.skipTest("needs Kivy")
        self.tmp = tempfile.TemporaryDirectory()
        home = os.path.realpath(self.tmp.name)
        self.folder = os.path.join(home, "Download", "VDL")
        os.makedirs(self.folder)
        self.data = os.path.join(home, "data")
        history = vdl_store.Store(os.path.join(self.data, "vdl.db"))
        test = self

        class Root(vdl_ctl_storage.StorageMixin):
            def __init__(self):
                self.history, self.folder, self.library_items = history, test.folder, {}
                self.said, self.sheets, self.confirms, self.searched = [], [], [], 0
                self.ids = FakeIds(storage_info=Label())
                self._sidecars, self._hidden_subs = {}, None

            def say(self, text, seconds=4):
                self.said.append(text)

            def _sheet(self, title, buttons, note="", on_dismiss=None):
                self.sheets.append({"title": title, "buttons": buttons, "note": note, "on_dismiss": on_dismiss})

            def _confirm_danger(self, title, note, ok_label, on_ok):
                self.confirms.append({"title": title, "note": note, "ok": ok_label, "run": on_ok})

            def _download_folders(self):
                return [self.folder], None

            def _search_now(self):
                self.searched += 1

            def _mark_missing(self, entry):
                self.marked = entry

            def _act(self, key, action):
                self.acted = (key, action)

            def _settings_file(self):
                return os.path.join(test.data, "settings.json")

        self.root = Root()
        patches = [mock.patch.object(vdl_ctl_storage, "_in_background", inline),
                   mock.patch.object(vdl_ctl_storage.core, "IS_ANDROID", False)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.root.history.close()
        self.tmp.cleanup()

    def entry(self, name, size=100, **fields):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        item_id = self.root.history.create_item("https://example.com/" + name, state=vdl_store.DONE,
                                                title=name, file_path=path, **fields)
        item = self.root.history.get(item_id)
        self.root.library_items[f"lib:{item_id}"] = item
        return f"lib:{item_id}", item

    # ----- deleting a file
    def test_delete_asks_first_then_deletes_and_removes_the_entry(self):
        key, item = self.entry("Serengeti.mp4", 2048)
        self.root.confirm_delete_file(key)
        self.assertTrue(os.path.exists(item["file_path"]))           # nothing yet: only asked
        (asked,) = self.root.confirms
        self.assertEqual(asked["ok"], "Delete file")
        self.assertIn("can't be undone", asked["note"])
        self.assertIn("Serengeti.mp4  -  2.0 KB", asked["note"])
        asked["run"]()
        self.assertFalse(os.path.exists(item["file_path"]))
        self.assertIsNone(self.root.history.get(item["id"]))
        self.assertIn("File deleted (2.0 KB freed)", self.root.said[-1])

    def test_a_file_outside_vdls_folder_is_explained_not_deleted(self):
        other = os.path.join(os.path.dirname(self.folder), "elsewhere.mp4")
        with open(other, "wb") as f:
            f.write(b"x")
        item_id = self.root.history.create_item("u", state=vdl_store.DONE, file_path=other)
        self.root.library_items["lib:x"] = self.root.history.get(item_id)
        self.root.confirm_delete_file("lib:x")
        self.assertFalse(self.root.confirms)
        self.assertEqual(self.root.sheets[-1]["title"], "VDL can't delete this file")
        self.assertTrue(os.path.exists(other))

    def test_an_already_missing_file_is_marked_missing(self):
        key, item = self.entry("gone.mp4")
        os.remove(item["file_path"])
        self.root.confirm_delete_file(key)
        self.assertFalse(self.root.confirms)
        self.assertEqual(self.root.marked["id"], item["id"])

    def test_a_failed_delete_keeps_the_entry(self):
        key, item = self.entry("v.mp4")
        self.root.confirm_delete_file(key)
        with mock.patch("os.remove", side_effect=PermissionError(13, "denied")):
            self.root.confirms[0]["run"]()
        self.assertIsNotNone(self.root.history.get(item["id"]))
        self.assertEqual(self.root.sheets[-1]["title"], "Not deleted")
        self.assertIn("The entry stays in your Library.", self.root.sheets[-1]["note"])

    # ----- backup
    def test_backup_reports_where_and_what_is_not_included(self):
        self.entry("a.mp4")
        self.root.backup_library()
        sheet = self.root.sheets[-1]
        self.assertEqual(sheet["title"], "Library backed up")
        self.assertIn("VDL backups", sheet["note"])
        self.assertIn("Not included: the downloaded files themselves", sheet["note"])
        self.assertIn("never uploads", sheet["note"])
        self.assertEqual(len(vdl_backup.list_backups(os.path.join(self.folder, "VDL backups"))), 1)

    def android(self):
        public = os.path.join(os.path.dirname(self.folder), "VDL-public")       # (Download/VDL)
        return mock.patch.multiple(vdl_ctl_storage, android_public_dir=mock.Mock(return_value=public)), \
            mock.patch.object(vdl_ctl_storage.core, "IS_ANDROID", True), \
            os.path.join(os.path.dirname(self.folder), "VDL backups")

    def test_android_saves_in_download_vdl_backups(self):
        public_patch, android, expected = self.android()
        with public_patch, android:
            self.root.backup_library()
            sheet = self.root.sheets[-1]
        self.assertIn("in Download/VDL backups.", sheet["note"])
        self.assertNotIn("uninstalled", sheet["note"])
        self.assertEqual([b[0] for b in sheet["buttons"]], ["Share", "OK"])
        self.assertEqual(len(vdl_backup.list_backups(expected)), 1)

    def test_android_falls_back_to_the_app_folder_and_says_so(self):
        public_patch, android, expected = self.android()
        with open(expected, "w") as f:                 # Download/VDL backups can't be made
            f.write("in the way")
        with public_patch, android:
            self.root.backup_library()
            sheet = self.root.sheets[-1]
        self.assertIn("deletes that folder if VDL is uninstalled", sheet["note"])
        self.assertEqual([b[0] for b in sheet["buttons"]], ["OK"])        # (no Share: Android can't)
        self.assertEqual(len(vdl_backup.list_backups(os.path.join(self.folder, "VDL backups"))), 1)

    def test_backup_failure_is_explained(self):
        with mock.patch.object(vdl_backup, "export_library", side_effect=vdl_backup.BackupError("no-space")):
            self.root.backup_library()
        self.assertEqual(self.root.sheets[-1]["title"], "The backup could not be made")
        self.assertIn("free space", self.root.sheets[-1]["note"])

    # ----- restore
    def make_backup(self):
        self.entry("a.mp4")
        self.root.backup_library()
        return vdl_backup.list_backups(os.path.join(self.folder, "VDL backups"))[0]["path"]

    def test_restore_shows_the_plan_and_only_then_adds(self):
        path = self.make_backup()
        other = vdl_store.Store(os.path.join(self.data, "other", "vdl.db"))
        self.root.history.close()
        self.root.history = other
        self.root._check_backup(path)
        sheet = self.root.sheets[-1]
        self.assertEqual(sheet["title"], "Restore this backup?")
        self.assertIn("Restoring adds 1 to your Library", sheet["note"])
        self.assertIn("Nothing in your Library is removed or changed", sheet["note"])
        self.assertEqual(other.count(), 0)                            # not before confirming
        sheet["buttons"][0][1]()
        self.assertEqual(other.count(), 1)
        self.assertIn("Restored: 1 added", self.root.said[-1])

    def test_nothing_to_restore(self):
        path = self.make_backup()
        self.root._check_backup(path)
        self.assertEqual(self.root.sheets[-1]["title"], "Nothing to restore")

    def test_a_bad_file_is_refused_with_a_reason(self):
        bad = os.path.join(self.folder, "VDL backups", "fake.zip")
        os.makedirs(os.path.dirname(bad), exist_ok=True)
        with open(bad, "w") as f:
            f.write("not a zip")
        self.root._check_backup(bad)
        sheet = self.root.sheets[-1]
        self.assertEqual(sheet["title"], "Can't restore this backup")
        self.assertIn("isn't a VDL Library backup", sheet["note"])
        self.assertIn("Nothing in your Library was changed.", sheet["note"])

    def test_desktop_lists_the_backups(self):
        path = self.make_backup()
        self.root.restore_library()
        sheet = self.root.sheets[-1]
        self.assertTrue(sheet["buttons"][0][0].startswith(os.path.basename(path)))

    def test_cancelled_android_pick_discards_the_copy(self):
        path = self.make_backup()
        with mock.patch.object(vdl_ctl_storage.vdl_files, "discard_picked") as discard:
            other = vdl_store.Store(os.path.join(self.data, "other", "vdl.db"))
            self.root.history.close()
            self.root.history = other
            self.root._check_backup(path, picked=True)
            self.root.sheets[-1]["on_dismiss"]()                       # closed without choosing
        discard.assert_called_once_with(path)
        self.assertEqual(other.count(), 0)

    # ----- Settings > Storage
    def test_storage_line(self):
        self.entry("a.mp4", 2048)
        with open(os.path.join(self.folder, "b.mp4.part"), "wb") as f:
            f.write(b"x" * 1024)
        self.root.history.create_item("https://example.com/p", state=vdl_store.PAUSED)
        self.root.refresh_storage_info()
        text = self.root.ids["storage_info"].text
        self.assertIn("Downloads: 1 file, 2.0 KB  -  Free space: ", text)
        self.assertIn("Unfinished downloads: 1  -  partly downloaded files: 1.0 KB", text)
        os.remove(os.path.join(self.folder, "b.mp4.part"))
        self.root.refresh_storage_info()
        self.assertIn("\nUnfinished downloads: 1", self.root.ids["storage_info"].text)
        self.assertNotIn("partly", self.root.ids["storage_info"].text)


if __name__ == "__main__":
    unittest.main()
