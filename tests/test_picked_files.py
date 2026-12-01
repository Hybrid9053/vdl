"""v2.7.0 audit L5: picked files - unusable names refused with a reason, VDL's
temporary copies cleaned up, and nothing outside VDL's own folder ever deleted. Offline."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_files  # noqa: E402


class Names(unittest.TestCase):
    def test_unusable_names(self):
        for name in (None, "", ".", "..", "  ", "...", "dir/..", "a\\..", "\x00"):
            self.assertIsNone(vdl_files.safe_picked_name(name), repr(name))

    def test_names_become_plain_file_names(self):
        self.assertEqual(vdl_files.safe_picked_name("Movie.en.srt"), "Movie.en.srt")
        self.assertEqual(vdl_files.safe_picked_name("../../etc/passwd"), "passwd")
        self.assertEqual(vdl_files.safe_picked_name("C:\\Users\\x\\sub.srt"), "sub.srt")
        self.assertEqual(vdl_files.safe_picked_name('a<b>:"c|?*.srt'), "abc.srt")
        self.assertEqual(len(vdl_files.safe_picked_name("x" * 400 + ".srt")), 150)


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.files = os.path.join(self.tmp.name, "files")
        self.picked = vdl_files.picked_dir(self.files)
        os.makedirs(self.picked)

    def tearDown(self):
        self.tmp.cleanup()

    def copy(self, name="sub.srt", age=0):
        own = tempfile.mkdtemp(dir=self.picked)
        path = os.path.join(own, name)
        open(path, "w").write("x")
        if age:
            t = time.time() - age
            os.utime(path, (t, t))
            os.utime(own, (t, t))
        return path

    def test_discard_removes_vdls_copy_and_its_folder(self):
        path = self.copy()
        vdl_files.discard_picked(path, self.files)
        self.assertEqual(os.listdir(self.picked), [])

    def test_discard_never_touches_anything_else(self):
        outside = os.path.join(self.tmp.name, "users-file.srt")
        open(outside, "w").write("x")
        for path in (outside, self.picked, os.path.join(self.picked, "..", "users-file.srt")):
            vdl_files.discard_picked(path, self.files)
        self.assertTrue(os.path.exists(outside))
        self.assertTrue(os.path.isdir(self.picked))
        vdl_files.discard_picked(None, self.files)                       # nothing to do

    def test_old_leftovers_are_pruned(self):
        old, new = self.copy("old.srt", age=3 * 24 * 3600), self.copy("new.srt")
        vdl_files.prune_picked(self.picked)
        self.assertFalse(os.path.exists(os.path.dirname(old)))
        self.assertTrue(os.path.exists(new))


if __name__ == "__main__":
    unittest.main()
