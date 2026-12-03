"""
v2.9.0 WP2: every build input is pinned, and the build scripts USE the pins.

- tools/pins.env holds full commit hashes, image digests, exact versions and
  checksums (no tags, no "latest", no abbreviations).
- V280_BUILD records the values verified against the build of the published
  v2.8.0 release (GitHub Actions run 47150440391; docs/BUILD.md). A pin that is
  changed on purpose changes this table in the same commit, with new evidence
  in docs/BUILD.md; nothing else may change it.
- The scripts and workflows read the pins instead of fetching "newest".
- The drift checks (tools/check_build_env.sh, tools/make_ytdlp_zip.py) really
  refuse wrong inputs.
Offline.
"""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_ytdlp_zip  # noqa: E402

V280_BUILD = {
    "BUILDOZER_IMAGE": "kivy/buildozer@sha256:92860ae3822fd533b90ab11f7c2272859980d34b791b1454a09a90e9849a5c7a",
    "P4A_URL": "https://github.com/kivy/python-for-android.git",
    "P4A_COMMIT": "58d21141f17c889bf8585f5665921d72028f8831",
    "ANDROID_BUILD_TOOLS": "37.0.0",
    "YTDLP_VERSION": "2026.11.23",
    "YTDLP_WHEEL_SHA256": "e9188e0c559905f7ee05acc1ba0b6fb3f310e7565bf6dea5f62b5300e0775e35",
    "ARIA2_URL": "https://github.com/aria2/aria2/releases/download/release-1.37.0/"
                 "aria2-1.37.0-aarch64-linux-android-build1.zip",
    "ARIA2_SHA256": "a22d18b621f06025926f581875b094e89899fda123a7d2286fe5841e1b4e13a1",
    "CI_PYTHON": "3.12.16",
}
V280_SPEC = {"android.api": "36", "android.minapi": "24", "android.ndk": "28c", "android.ndk_api": "24"}
V280_APK_PACKAGES = {"certifi": "2026.11.20", "chardet": "7.7.0", "charset-normalizer": "3.5.3",
                     "filetype": "1.2.0", "idna": "3.20", "requests": "2.34.2", "six": "1.17.0",
                     "urllib3": "2.8.0"}
V280_ACTIONS = {"actions/checkout": "11d5960a326750d5838078e36cf38b85af677262",
                "actions/cache": "0057852bfaa89a56745cba8c7296529d2fc39830",
                "actions/setup-python": "a26af69be951a213d495a4c3e4e4022e16d87065",
                "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
                "softprops/action-gh-release": "3bb12739c298aeb8a4eeaf626c5b8d85266b0e65"}

SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA64 = re.compile(r"^[0-9a-f]{64}$")


def read(rel):
    with open(os.path.join(ROOT, rel)) as f:
        return f.read()


def spec_values():
    out = {}
    for line in read("buildozer.spec").splitlines():
        m = re.match(r"^([a-z0-9_.]+)\s*=\s*(.*?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def constraints():
    out = {}
    for line in read("tools/android-constraints.txt").splitlines():
        line = line.split("#")[0].strip()
        if line:
            out[line] = None
    return out


class PinFile(unittest.TestCase):
    maxDiff = None
    def setUp(self):
        self.pins = make_ytdlp_zip.load_pins()

    def test_every_line_is_plain_key_value(self):
        for line in read("tools/pins.env").splitlines():
            if line.strip() and not line.startswith("#"):
                self.assertRegex(line, r"^[A-Z0-9_]+=[^\s'\"]+$", "no quotes or spaces: bash and Python read it")

    def test_values_are_complete_not_abbreviated(self):
        p = self.pins
        self.assertRegex(p["BUILDOZER_IMAGE"], r"^kivy/buildozer@sha256:[0-9a-f]{64}$")
        self.assertRegex(p["P4A_COMMIT"], SHA40)
        self.assertRegex(p["YTDLP_WHEEL_SHA256"], SHA64)
        self.assertRegex(p["ARIA2_SHA256"], SHA64)
        self.assertRegex(p["YTDLP_VERSION"], r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
        self.assertRegex(p["ANDROID_BUILD_TOOLS"], r"^\d+\.\d+\.\d+$")
        self.assertRegex(p["CI_PYTHON"], r"^\d+\.\d+\.\d+$")
        self.assertTrue(p["P4A_URL"].startswith("https://") and p["ARIA2_URL"].startswith("https://"))

    def test_values_are_the_ones_that_built_v2_8_0(self):
        self.assertEqual(self.pins, V280_BUILD)


class DirectlyReadPins(unittest.TestCase):
    """Pins that buildozer, pip or GitHub Actions read in their own files."""

    def test_buildozer_spec(self):
        spec = spec_values()
        for key, value in V280_SPEC.items():
            self.assertEqual(spec.get(key), value, key)
        for key in ("p4a.commit", "p4a.branch", "p4a.url", "p4a.fork", "p4a.source_dir"):
            self.assertNotIn(key, spec, f"{key} would bypass tools/patch_p4a.sh (pinned commit + fixes)")
        for dep in spec["android.gradle_dependencies"].split(","):
            self.assertRegex(dep.strip(), r"^[\w.-]+:[\w.-]+:\d+(\.\d+)+$", "exact Maven versions only")
        self.assertNotRegex(spec["requirements"], r"[<>=~]", "Python package versions belong in "
                                                           "tools/android-constraints.txt")

    def test_android_constraints_are_exact_and_the_v2_8_0_ones(self):
        got = {}
        for line in constraints():
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*$", "exact versions only")
            name, version = line.split("==")
            got[name.lower()] = version
        self.assertEqual(got, V280_APK_PACKAGES)

    def test_workflow_actions_pinned_by_full_commit(self):
        for wf in ("build-apk.yml", "tests.yml"):
            text = read(f".github/workflows/{wf}")
            uses = re.findall(r"uses:\s*(\S+)", text)
            self.assertTrue(uses)
            for ref in uses:
                name, _, sha = ref.partition("@")
                self.assertRegex(sha, SHA40, f"{wf}: {ref} must be a full commit")
                self.assertEqual(sha, V280_ACTIONS[name], f"{wf}: {name}")
            for runner in re.findall(r"runs-on:\s*(\S+)", text):
                self.assertNotIn("latest", runner, f"{wf}: runner image must be named")


class ScriptsUseThePins(unittest.TestCase):
    def test_no_unpinned_build_image(self):
        for rel in ("build-apk.sh", "tools/prepare_android.sh", ".github/workflows/build-apk.yml"):
            text = read(rel)
            self.assertNotIn("kivy/buildozer", text, f"{rel}: the image is named only in tools/pins.env")
            self.assertIn('"$BUILDOZER_IMAGE"', text, rel)

    def test_every_android_build_uses_constraints_and_is_checked(self):
        for rel in ("build-apk.sh", ".github/workflows/build-apk.yml"):
            text = read(rel)
            builds = re.findall(r'"\$BUILDOZER_IMAGE" android (?:release|debug)', text)
            self.assertTrue(builds, rel)
            constraint = "-e PIP_CONSTRAINT=/home/user/hostcwd/tools/android-constraints.txt"
            self.assertEqual(text.count(constraint), len(builds), f"{rel}: every build pins PyPI packages")
            self.assertIn("tools/check_build_env.sh", text, rel)
            self.assertIn("build-tools/$ANDROID_BUILD_TOOLS", text, f"{rel}: split/verify with pinned tools")
            self.assertNotIn("sort -V | tail -1", text, f"{rel}: never 'the newest build-tools'")

    def test_release_workflow_loads_pins(self):
        text = read(".github/workflows/build-apk.yml")
        self.assertIn("tools/pins.env >> \"$GITHUB_ENV\"", text)
        self.assertIn("python-version: ${{ env.CI_PYTHON }}", text)
        self.assertIn('"yt-dlp==$YTDLP_VERSION"', text, "unit tests run against the bundled yt-dlp")

    def test_p4a_is_fetched_at_the_pinned_commit(self):
        text = read("tools/patch_p4a.sh")
        self.assertIn(". tools/pins.env", text)
        self.assertIn('fetch -q --depth 1 origin "$P4A_COMMIT"', text)
        self.assertIn('"$P4A_HEAD" != "$P4A_COMMIT"', text, "an existing checkout at another commit is refused")
        self.assertNotRegex(text, r"git clone[^\n]*-b master", "never 'whatever master is today'")

    def test_prepare_android_has_no_inline_versions(self):
        text = read("tools/prepare_android.sh")
        self.assertIn(". tools/pins.env", text)
        self.assertNotRegex(text, r"[0-9a-f]{64}", "checksums live in tools/pins.env")
        self.assertNotRegex(text, r"https://", "URLs live in tools/pins.env")

    def test_ytdlp_zip_never_asks_pypi_for_latest(self):
        text = read("tools/make_ytdlp_zip.py")
        self.assertNotIn("pypi/yt-dlp/json", text)
        self.assertIn('pypi/yt-dlp/{version}/json', text)


class YtdlpZipRefusesWrongInput(unittest.TestCase):
    def test_wrong_release_refused(self):
        meta = {"info": {"version": "2099.01.01"}, "urls": []}
        with self.assertRaises(SystemExit):
            make_ytdlp_zip.pick_wheel(meta, "2026.11.23")

    def test_picks_the_one_pure_python_wheel(self):
        meta = {"info": {"version": "2026.11.23"}, "urls": [
            {"packagetype": "sdist", "filename": "yt_dlp-2026.11.23.tar.gz"},
            {"packagetype": "bdist_wheel", "filename": "yt_dlp-2026.11.23-py3-none-any.whl", "url": "u"}]}
        self.assertEqual(make_ytdlp_zip.pick_wheel(meta, "2026.11.23")["url"], "u")

    def test_checksum_must_match_the_pin_and_pypi(self):
        data = b"wheel bytes"
        good = hashlib.sha256(data).hexdigest()
        self.assertEqual(make_ytdlp_zip.check_wheel(data, good, good, "w"), good)
        with self.assertRaises(SystemExit):
            make_ytdlp_zip.check_wheel(data, "0" * 64, good, "w")          # not the pinned file
        with self.assertRaises(SystemExit):
            make_ytdlp_zip.check_wheel(data, good, "0" * 64, "w")          # PyPI disagrees


@unittest.skipUnless(os.name == "posix", "shell script")
class BuildEnvCheckRefusesDrift(unittest.TestCase):
    """tools/check_build_env.sh against a fake ~/.buildozer."""

    def run_check(self, build_tools, platform="android-36", ndk="android-ndk-r28c"):
        with tempfile.TemporaryDirectory() as bz:
            sdk = os.path.join(bz, "android", "platform", "android-sdk")
            for bt in build_tools:
                os.makedirs(os.path.join(sdk, "build-tools", bt))
            os.makedirs(os.path.join(sdk, "platforms", platform))
            os.makedirs(os.path.join(bz, "android", "platform", ndk))
            env = dict(os.environ, P4A_DIR=os.path.join(bz, "no-p4a"))
            return subprocess.run(["bash", os.path.join(ROOT, "tools", "check_build_env.sh"), bz],
                                  capture_output=True, text=True, env=env)

    def test_pinned_sdk_accepted(self):
        r = self.run_check(["37.0.0"])
        self.assertIn("OK   build-tools 37.0.0", r.stdout)
        self.assertIn("OK   SDK platform android-36", r.stdout)
        self.assertIn("OK   NDK r28c", r.stdout)
        self.assertIn("FAIL python-for-android is none", r.stderr)    # fake home has no p4a
        self.assertNotEqual(r.returncode, 0)

    def test_newer_build_tools_refused(self):
        r = self.run_check(["37.0.0", "38.0.0"])
        self.assertIn("newest build-tools", r.stderr)
        self.assertIn("'38.0.0', pinned 37.0.0", r.stderr)
        self.assertNotEqual(r.returncode, 0)

    def test_other_platform_and_ndk_refused(self):
        r = self.run_check(["37.0.0"], platform="android-35", ndk="android-ndk-r27c")
        self.assertIn("SDK platform android-36 missing", r.stderr)
        self.assertIn("NDK r28c missing", r.stderr)


class Documented(unittest.TestCase):
    def test_build_md_states_every_pin(self):
        doc = read("docs/BUILD.md")
        for key, value in V280_BUILD.items():
            self.assertTrue(value in doc, f"docs/BUILD.md must state {key}: {value}")
        for name, version in V280_APK_PACKAGES.items():
            self.assertTrue(f"{name}=={version}" in doc, f"docs/BUILD.md must state {name}=={version}")
        for sha in V280_ACTIONS.values():
            self.assertTrue(sha in doc, f"docs/BUILD.md must state {sha}")


if __name__ == "__main__":
    unittest.main()
