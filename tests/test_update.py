"""v2.8 in-app update (vdl_update): the right APK is chosen, downloaded and only
kept when its size and GitHub's SHA-256 match. Offline (downloads are faked)."""

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vdl_core as core  # noqa: E402
import vdl_update as vu  # noqa: E402

APK = b"PK\x03\x04" + os.urandom(300000)
SHA = hashlib.sha256(APK).hexdigest()


def asset(name, data=APK, digest=True, url=None):
    return {"name": name, "size": len(data), "browser_download_url": url or f"https://github.com/x/{name}",
            "digest": f"sha256:{hashlib.sha256(data).hexdigest()}" if digest else None}


class FakeResponse(io.BytesIO):
    def __init__(self, data, length=True):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))} if length else {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener_for(data, fail_after=None):
    def opener(url, timeout):
        if fail_after is not None:
            class Broken(FakeResponse):
                def read(self, n=-1):
                    if self.tell() >= fail_after:
                        raise OSError(104, "Connection reset by peer")
                    return super().read(n)
            return Broken(data)
        return FakeResponse(data)
    return opener


class ChooseAsset(unittest.TestCase):
    ASSETS = [asset("VDL-v2.8.0-all-devices.apk"), asset("VDL-v2.8.0-arm64-v8a.apk"),
              asset("VDL-v2.8.0-armeabi-v7a.apk"), {"name": "notes.txt", "browser_download_url": "u"}]

    def test_this_phones_apk_with_checksum(self):
        a = vu.release_asset(self.ASSETS, "arm64-v8a")
        self.assertEqual((a["name"], a["size"], a["sha256"]), ("VDL-v2.8.0-arm64-v8a.apk", len(APK), SHA))

    def test_unknown_cpu_gets_all_devices(self):
        self.assertEqual(vu.release_asset(self.ASSETS, "mips")["name"], "VDL-v2.8.0-all-devices.apk")
        self.assertEqual(vu.release_asset(self.ASSETS)["name"], "VDL-v2.8.0-all-devices.apk")

    def test_bad_or_missing_digest(self):
        a = asset("VDL-v2.8.0-all-devices.apk")
        a["digest"] = "sha256:nothex"
        self.assertIsNone(vu.release_asset([a])["sha256"])
        self.assertIsNone(vu.release_asset([asset("VDL-v2.8.0-all-devices.apk", digest=False)])["sha256"])
        self.assertIsNone(vu.release_asset([{"name": "notes.txt"}]))

    def test_check_for_update_returns_the_asset(self):
        body = json.dumps({"tag_name": "v2.8.0", "html_url": "https://github.com/r", "assets": self.ASSETS}).encode()
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(body)):
            info = core.check_for_update(current="2.7.0", abi="armeabi-v7a")
        self.assertEqual(info["asset"]["name"], "VDL-v2.8.0-armeabi-v7a.apk")
        self.assertEqual(info["asset"]["sha256"], SHA)
        self.assertEqual(info["apk_url"], "https://github.com/x/VDL-v2.8.0-armeabi-v7a.apk")   # 2.7-style still there


def ready(name, data=APK, digest=True, url=None):
    """An update file as release_asset() hands it to download()."""
    return vu.release_asset([asset(name, data, digest, url)])


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "updates")

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_download_is_kept_with_progress(self):
        seen = []
        path = vu.download(ready("VDL-v2.8.0-arm64-v8a.apk"), self.dir, "2.8.0",
                           progress=lambda d, t: seen.append((d, t)), opener=opener_for(APK))
        self.assertEqual(os.path.basename(path), "VDL-v2.8.0.apk")
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), APK)
        self.assertEqual(seen[-1], (len(APK), len(APK)))
        self.assertEqual(os.listdir(self.dir), ["VDL-v2.8.0.apk"])

    def assert_refused(self, a, opener, words):
        with self.assertRaises(vu.UpdateError) as cm:
            vu.download(a, self.dir, "2.8.0", opener=opener)
        self.assertIn(words, str(cm.exception))
        self.assertEqual(os.listdir(self.dir) if os.path.isdir(self.dir) else [], [])   # nothing left

    def test_damaged_file_is_refused(self):
        bad = bytearray(APK)
        bad[1000] ^= 0xFF
        self.assert_refused(ready("VDL.apk"), opener_for(bytes(bad)), "checksum")

    def test_incomplete_and_oversized(self):
        self.assert_refused(ready("VDL.apk"), opener_for(APK[:-10]), "incomplete")
        self.assert_refused(ready("VDL.apk"), opener_for(APK + b"x" * 10), "larger")

    def test_interrupted(self):
        self.assert_refused(ready("VDL.apk"), opener_for(APK, fail_after=100000), "interrupted")

    def test_only_https(self):
        self.assert_refused(ready("VDL.apk", url="http://example.com/VDL.apk"), opener_for(APK), "No update file")
        self.assert_refused(None, opener_for(APK), "No update file")

    def test_cancel(self):
        with self.assertRaises(vu.UpdateError):
            vu.download(ready("VDL.apk"), self.dir, "2.8.0", cancelled=lambda: True, opener=opener_for(APK))
        self.assertEqual(os.listdir(self.dir), [])

    def test_without_digest_size_still_checked(self):
        path = vu.download(ready("VDL.apk", digest=False), self.dir, "2.8.0", opener=opener_for(APK))
        self.assertTrue(os.path.exists(path))

    def test_clean(self):
        os.makedirs(self.dir)
        for n in ("VDL-v2.7.9.apk", "VDL-v2.8.0.apk.part", "keep.txt", "VDL-v2.8.0.apk"):
            open(os.path.join(self.dir, n), "w").close()
        vu.clean(self.dir, keep=os.path.join(self.dir, "VDL-v2.8.0.apk"))
        self.assertEqual(sorted(os.listdir(self.dir)), ["VDL-v2.8.0.apk", "keep.txt"])
        vu.clean(os.path.join(self.tmp.name, "nope"))                     # missing folder: fine

    def test_file_name_is_safe(self):
        self.assertEqual(vu.file_name("2.8.0/../../x"), "VDL-v2.8.0....x.apk")


if __name__ == "__main__":
    unittest.main()
