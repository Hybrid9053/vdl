"""
v2.9.0 WP6: tools/verify_release.sh refuses APKs whose versionCode is not
higher than the last published release's (v2.8.0: 102420800), because
Android would refuse them as an update.

The versionCode must come from the APK itself. Each test APK here carries
its own badging text, and the fake aapt2 (given through BUILD_TOOLS, as the
script allows) prints the badging stored in the APK it is asked about. So
the value checked is the one in the file, and nothing else is passed to the
script. The other checks of the script fail on these fake APKs; only the
versionCode lines are looked at.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "tools", "verify_release.sh")
NAMES = ["all-devices", "arm64-v8a", "armeabi-v7a", "x86_64"]

FAKE_TOOLS = {
    "aapt2": '#!/bin/bash\n[ "$1" = dump ] && [ "$2" = badging ] && exec unzip -p "$3" badging.txt\nexit 1\n',
    "apksigner": "#!/bin/bash\nexit 1\n",
    "zipalign": "#!/bin/bash\nexit 0\n",
}


def badging(version, code):
    code_part = f" versionCode='{code}'" if code is not None else ""
    return (f"package: name='org.vdlapp.vdl'{code_part} versionName='{version}' "
            f"platformBuildVersionName='16' compileSdkVersion='36'\nminSdkVersion:'24'\n")


@unittest.skipUnless(shutil.which("bash") and shutil.which("unzip"), "needs bash and unzip")
class VersionCodeCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.tools = os.path.join(self.tmp, "build-tools")
        os.makedirs(self.tools)
        for name, text in FAKE_TOOLS.items():
            path = os.path.join(self.tools, name)
            with open(path, "w") as f:
                f.write(text)
            os.chmod(path, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_script(self, version, codes):
        """verify_release.sh --dir on 4 APKs with these versionCodes -> {apk name: versionCode line}."""
        apks = os.path.join(self.tmp, f"apks-{version}-{'-'.join(map(str, codes))}")
        os.makedirs(apks)
        for name, code in zip(NAMES, codes):
            with zipfile.ZipFile(os.path.join(apks, f"VDL-v{version}-{name}.apk"), "w") as z:
                z.writestr("badging.txt", badging(version, code))
        env = dict(os.environ, BUILD_TOOLS=self.tools, HOME=self.tmp)
        run = subprocess.run(["bash", SCRIPT, "--dir", apks, version], capture_output=True, text=True,
                             env=env, timeout=120)
        lines, current = {}, None
        for line in re.sub(r"\x1b\[[0-9;]*m", "", run.stdout).splitlines():
            if line.startswith("== VDL-"):
                current = line[3:].strip()
            elif "versionCode" in line:
                lines[current] = line.strip()
        self.assertNotEqual(run.returncode, 0)      # the fake APKs fail other checks anyway
        return lines

    def test_higher_is_accepted(self):
        lines = self.run_script("2.9.0", [102420900] * 4)
        self.assertEqual(len(lines), 4, lines)
        for line in lines.values():
            self.assertEqual(line, "OK   versionCode 102420900 is higher than v2.8.0's 102420800")

    def test_equal_is_refused(self):
        for line in self.run_script("2.9.0", [102420800] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '102420800' is not higher"), line)

    def test_lower_is_refused(self):
        for line in self.run_script("2.9.0", [102420700] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '102420700' is not higher"), line)

    def test_missing_is_refused(self):
        for line in self.run_script("2.9.0", [None] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '' is not higher"), line)

    def test_each_apk_is_read(self):
        lines = self.run_script("2.9.0", [102420900, 102420800, 102420900, 102420700])
        self.assertEqual({k: v.split()[0] for k, v in lines.items()},
                         {"VDL-v2.9.0-all-devices.apk": "OK", "VDL-v2.9.0-arm64-v8a.apk": "FAIL",
                          "VDL-v2.9.0-armeabi-v7a.apk": "OK", "VDL-v2.9.0-x86_64.apk": "FAIL"})

    def test_older_releases_are_not_compared(self):
        # re-checking v2.8.0 itself, or an older release, must not demand a higher code
        self.assertEqual(self.run_script("2.8.0", [102420800] * 4), {})
        self.assertEqual(self.run_script("2.7.0", [102420700] * 4), {})


if __name__ == "__main__":
    unittest.main()
