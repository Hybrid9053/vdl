"""
v3.0 Phase 1: deleting a download's file safely, and the storage figures -
vdl_storage.py.

delete_media() deletes only the download's own file inside one of VDL's
download folders: never a download folder itself or one that contains it,
never anything outside them (also not through "..", links or a link inside
a torrent folder), never the backup folder, a folder only when it is a
torrent's own folder, and only subtitle files VDL saved. A missing file is
reported as missing (the caller just removes the entry).
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import vdl_storage  # noqa: E402
import vdl_store  # noqa: E402
from vdl_storage import check_deletable, delete_media  # noqa: E402


def write(path, size=100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.root = os.path.join(self.home, "Download", "VDL")
        self.other = os.path.join(self.home, "Pictures")
        os.makedirs(self.root)
        os.makedirs(self.other)
        self.roots = [self.root]

    def tearDown(self):
        self.tmp.cleanup()


class Deleting(Base):
    def test_deletes_the_file_and_reports_the_space(self):
        video = write(os.path.join(self.root, "Serengeti.mp4"), 1234)
        keep = write(os.path.join(self.root, "Other.mp4"))
        r = delete_media(video, self.roots)
        self.assertEqual((r.status, r.freed), ("deleted", 1234))
        self.assertFalse(os.path.exists(video))
        self.assertTrue(os.path.exists(keep))

    def test_missing_file_is_missing_not_an_error(self):
        r = delete_media(os.path.join(self.root, "gone.mp4"), self.roots)
        self.assertEqual((r.status, r.reason), ("missing", "missing"))

    def test_no_path(self):
        self.assertEqual(delete_media(None, self.roots).status, "refused")
        self.assertEqual(delete_media("", self.roots).status, "refused")

    def test_outside_the_download_folders_is_refused(self):
        photo = write(os.path.join(self.other, "family.jpg"))
        r = delete_media(photo, self.roots)
        self.assertEqual((r.status, r.reason), ("refused", "outside"))
        self.assertTrue(os.path.exists(photo))

    def test_dot_dot_cannot_escape(self):
        photo = write(os.path.join(self.other, "family.jpg"))
        sneaky = os.path.join(self.root, "..", "..", "Pictures", "family.jpg")
        self.assertEqual(delete_media(sneaky, self.roots).status, "refused")
        self.assertTrue(os.path.exists(photo))

    def test_a_download_folder_itself_or_its_parent_is_refused(self):
        write(os.path.join(self.root, "a.mp4"))
        for path in (self.root, os.path.dirname(self.root), self.home):
            with self.subTest(path=path):
                self.assertEqual(delete_media(path, self.roots, is_torrent=True).status, "refused")
        self.assertTrue(os.path.exists(os.path.join(self.root, "a.mp4")))

    def test_a_second_download_folder_inside_the_first_is_protected(self):
        inner = os.path.join(self.root, "Phone")
        write(os.path.join(inner, "a.mp4"))
        r = delete_media(inner, [self.root, inner], is_torrent=True)
        self.assertEqual(r.status, "refused")
        self.assertTrue(os.path.exists(os.path.join(inner, "a.mp4")))

    def test_links_are_never_followed(self):
        photo = write(os.path.join(self.other, "family.jpg"))
        link = os.path.join(self.root, "video.mp4")
        os.symlink(photo, link)
        r = delete_media(link, self.roots)
        self.assertEqual((r.status, r.reason), ("refused", "link"))
        self.assertTrue(os.path.exists(photo))
        inner = write(os.path.join(self.root, "real.mp4"))
        link2 = os.path.join(self.root, "alias.mp4")
        os.symlink(inner, link2)
        self.assertEqual(delete_media(link2, self.roots).status, "refused")
        self.assertTrue(os.path.exists(inner))

    def test_a_download_folder_reached_through_a_link_still_works(self):
        alias = os.path.join(self.home, "alias")
        os.symlink(self.root, alias)
        video = write(os.path.join(self.root, "v.mp4"))
        self.assertEqual(delete_media(os.path.join(alias, "v.mp4"), [alias]).status, "deleted")
        self.assertFalse(os.path.exists(video))

    def test_a_folder_is_deleted_only_for_a_torrent(self):
        folder = os.path.join(self.root, "Ubuntu ISO")
        write(os.path.join(folder, "ubuntu.iso"), 500)
        write(os.path.join(folder, "docs", "readme.txt"), 50)
        r = delete_media(folder, self.roots, is_torrent=False)
        self.assertEqual((r.status, r.reason), ("refused", "folder"))
        self.assertTrue(os.path.isdir(folder))
        r = delete_media(folder, self.roots, is_torrent=True)
        self.assertEqual((r.status, r.freed), ("deleted", 550))
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(os.path.isdir(self.root))

    def test_a_torrent_folder_deeper_down_is_refused(self):
        deep = os.path.join(self.root, "Series", "Season 1")
        write(os.path.join(deep, "e1.mkv"))
        self.assertEqual(delete_media(deep, self.roots, is_torrent=True).reason, "folder")

    def test_a_link_inside_a_torrent_folder_is_removed_not_its_target(self):
        folder = os.path.join(self.root, "Torrent")
        write(os.path.join(folder, "a.bin"))
        photo = write(os.path.join(self.other, "family.jpg"))
        os.symlink(photo, os.path.join(folder, "family.jpg"))
        os.symlink(self.other, os.path.join(folder, "pictures"))
        self.assertEqual(delete_media(folder, self.roots, is_torrent=True).status, "deleted")
        self.assertTrue(os.path.exists(photo))
        self.assertTrue(os.path.isdir(self.other))

    def test_the_backup_folder_is_never_deleted(self):
        backups = os.path.join(self.root, "VDL backups")
        zipped = write(os.path.join(backups, "VDL-library-2026-12-08-120000.zip"))
        self.assertEqual(delete_media(backups, self.roots, is_torrent=True).status, "refused")
        self.assertEqual(delete_media(zipped, self.roots).status, "refused")
        self.assertTrue(os.path.exists(zipped))

    def test_only_vdl_subtitles_are_deleted_with_the_video(self):
        video = write(os.path.join(self.root, "Film.mp4"))
        vdl_sub = write(os.path.join(self.root, "Film.en.srt"))
        users_sub = write(os.path.join(self.root, "Film.mine.srt"))       # not passed: the user's file
        outside_sub = write(os.path.join(self.other, "Film.sw.srt"))
        r = delete_media(video, self.roots, own_subtitles=[vdl_sub, outside_sub, None,
                                                           os.path.join(self.root, "gone.srt")])
        self.assertEqual((r.status, r.subtitles), ("deleted", 1))
        self.assertFalse(os.path.exists(vdl_sub))
        self.assertTrue(os.path.exists(users_sub))
        self.assertTrue(os.path.exists(outside_sub))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can delete anything")
    def test_not_allowed_is_reported_and_the_file_kept(self):
        locked = os.path.join(self.root, "locked")
        video = write(os.path.join(locked, "v.mp4"))
        os.chmod(locked, 0o555)
        try:
            r = delete_media(video, self.roots)
        finally:
            os.chmod(locked, 0o755)
        self.assertEqual((r.status, r.reason), ("failed", "permission"))
        self.assertTrue(os.path.exists(video))

    def test_check_deletable_reasons(self):
        video = write(os.path.join(self.root, "v.mp4"))
        self.assertEqual(check_deletable(video, self.roots), (os.path.realpath(video), ""))
        self.assertEqual(check_deletable(video, []), (None, "outside"))
        self.assertEqual(check_deletable(os.path.join(self.root, "x"), self.roots), (None, "missing"))


class StorageFigures(Base):
    def setUp(self):
        super().setUp()
        self.store = vdl_store.Store(os.path.join(self.home, "data", "vdl.db"))

    def tearDown(self):
        self.store.close()
        super().tearDown()

    def test_summary(self):
        s = self.store
        a = write(os.path.join(self.root, "a.mp4"), 1000)
        folder = os.path.join(self.root, "Torrent")
        write(os.path.join(folder, "x.bin"), 300)
        s.create_item("u1", state=vdl_store.DONE, file_path=a, bytes_total=999999)       # measured: 1000
        s.create_item("u2", state=vdl_store.DONE, file_path=folder, category="Torrents")
        s.create_item("u3", state=vdl_store.DONE, file_path="/elsewhere/old.mp4", bytes_total=50)  # can't measure
        s.create_item("u4", state=vdl_store.MISSING, file_path=os.path.join(self.root, "gone.mp4"))
        s.create_item("u5", state=vdl_store.PAUSED)
        s.create_item("u6", state=vdl_store.FAILED)
        s.create_item("u7", state=vdl_store.CANCELLED)
        write(os.path.join(self.root, "b.mp4.part"), 70)
        write(os.path.join(self.root, "c.f137.mp4.ytdl"), 5)
        write(os.path.join(folder, "y.bin.aria2"), 20)
        write(os.path.join(self.root, "VDL backups", "VDL-library-1.zip"), 40)
        write(os.path.join(self.root, "VDL backups", "skip.part"), 1)            # not a download piece
        out = vdl_storage.summary(s.storage_rows(), self.roots, os.path.join(self.root, "VDL backups"))
        self.assertEqual(out["files"], 3)
        self.assertEqual(out["bytes"], 1000 + 300 + 20 + 50)    # (the torrent's .aria2 is inside its folder)
        self.assertEqual(out["missing"], 1)
        self.assertEqual(out["unfinished"], 2)
        self.assertEqual((out["partial_count"], out["partial_bytes"]), (3, 95))
        self.assertEqual((out["backups"], out["backup_bytes"]), (1, 40))
        self.assertIsInstance(out["free"], int)

    def test_empty_and_missing_folders(self):
        out = vdl_storage.summary([], [os.path.join(self.home, "nowhere")], None)
        self.assertEqual((out["files"], out["bytes"], out["partial_count"], out["backups"]), (0, 0, 0, 0))
        self.assertIsInstance(out["free"], int)                  # (its nearest existing parent)

    def test_partial_names(self):
        for name in ("a.mp4.part", "a.part", "a.ytdl", "a.iso.aria2", "a.crdownload", "a.temp.mp4",
                     "a.mp4.part-Frag3"):
            self.assertTrue(vdl_storage.is_partial(name), name)
        for name in ("a.mp4", "party.mp3", "partner.mkv", "a.srt"):
            self.assertFalse(vdl_storage.is_partial(name), name)


if __name__ == "__main__":
    unittest.main()
