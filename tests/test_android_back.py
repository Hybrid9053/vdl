"""
Android 16 Back (2.9.0 known issue B1): with targetSdk 36, Android 16 no longer
sends the Back key to the app (predictive back), so Back with a sheet open closed
VDL instead of the sheet. The fix is Android's documented opt-out in the manifest
(android:enableOnBackInvokedCallback="false"), so Back reaches Kivy's on_keyboard
(key 27) as on Android 15 and older. The APK's manifest is checked with aapt2 in
the 3.0 report; these tests keep the build configuration and the Python side.
"""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def spec_value(key):
    for line in read("buildozer.spec").splitlines():
        m = re.match(r"^([a-z0-9_.]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) == key:
            return m.group(2)
    return None


class BackOptOut(unittest.TestCase):
    def test_the_build_adds_the_opt_out_to_the_application_tag(self):
        path = spec_value("android.extra_manifest_application_arguments")
        self.assertEqual(path, "android_res/manifest_application_arguments.xml")
        # buildozer puts the file's text verbatim inside <application ...>: attributes only
        self.assertEqual(read(path).strip(), 'android:enableOnBackInvokedCallback="false"')

    def test_still_targets_api_36(self):
        # the opt-out is documented for targetSdk 36; a higher target must recheck it
        self.assertEqual(spec_value("android.api"), "36")

    def test_the_attribute_file_is_not_packed_into_the_app(self):
        self.assertIn("android_res", [d.strip() for d in (spec_value("source.exclude_dirs") or "").split(",")])

    def test_back_still_goes_to_kivy(self):
        src = read("main.py")
        self.assertIn("Window.bind(on_keyboard=self._on_key)", src)
        self.assertRegex(src, r"if key == 27 and [^\n]*\n\s+return self\.root_widget\.go_back\(\)")


if __name__ == "__main__":
    unittest.main()
