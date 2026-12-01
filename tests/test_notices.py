"""v2.7.0 audit L6: licence notices are complete, consistent and shipped in the app. Offline."""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import vdl_notices  # noqa: E402


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


class Notices(unittest.TestCase):
    def test_app_copy_of_the_licence_is_the_repository_copy(self):
        self.assertEqual(vdl_notices.APACHE_2_0, read("LICENSES/Apache-2.0.txt"))
        self.assertIn("TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION", vdl_notices.APACHE_2_0)

    def test_media3_version_matches_the_build(self):
        spec = read("buildozer.spec")
        built = set(re.findall(r"androidx\.media3:media3-[a-z]+:([0-9.]+)", spec))
        self.assertEqual(len(built), 1)
        version = built.pop()
        media3 = [v for name, v, _ in vdl_notices.PLAYER_LIBRARIES if "Media3" in name]
        self.assertEqual(media3, [version])
        self.assertIn(f"| {version} |", read("THIRD_PARTY_NOTICES.md"))

    def test_every_player_library_is_documented_with_the_same_version(self):
        notices = read("THIRD_PARTY_NOTICES.md")
        for name, version, licence in vdl_notices.PLAYER_LIBRARIES:
            self.assertEqual(licence, "Apache-2.0")
            self.assertIn(version, notices, name)

    def test_shown_in_the_app(self):
        text = vdl_notices.text()
        self.assertIn("Kotlin standard library 2.2.10", text)
        self.assertIn("Guava (Android) 33.3.1-android", text)
        self.assertTrue(text.rstrip().endswith("limitations under the License."))
        self.assertIn("show_licences", read("vdl_ui.py"))


if __name__ == "__main__":
    unittest.main()
