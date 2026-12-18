"""
v2.9.0 WP6: tools/verify_release.sh refuses APKs whose versionCode is not
higher than the last published release's (v3.1.0: 102430100), because
Android would refuse them as an update.

The versionCode must come from the APK itself. Each test APK here carries
its own badging text, and the fake aapt2 (given through BUILD_TOOLS, as the
script allows) prints the badging stored in the APK it is asked about. So
the value checked is the one in the file, and nothing else is passed to the
script. The other checks of the script fail on these fake APKs; only the
versionCode lines are looked at.

v2.9.0 RC: PackagingGuard covers the check against build-machine leftovers;
PublishedDigest the GitHub SHA-256 digest of every published APK.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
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


def badging(version, code, abis=None):
    code_part = f" versionCode='{code}'" if code is not None else ""
    native = f"native-code: {' '.join(repr(a) for a in abis)}\n" if abis else ""
    return (f"package: name='org.vdlapp.vdl'{code_part} versionName='{version}' "
            f"platformBuildVersionName='16' compileSdkVersion='36'\nminSdkVersion:'24'\n{native}")


class FakeToolsCase(unittest.TestCase):
    """A temp dir with the fake build tools, given to the script through BUILD_TOOLS."""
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


@unittest.skipUnless(shutil.which("bash") and shutil.which("unzip"), "needs bash and unzip")
class VersionCodeCheck(FakeToolsCase):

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
        lines = self.run_script("3.1.1", [102430101] * 4)
        self.assertEqual(len(lines), 4, lines)
        for line in lines.values():
            self.assertEqual(line, "OK   versionCode 102430101 is higher than v3.1.0's 102430100")

    def test_equal_is_refused(self):
        for line in self.run_script("3.1.1", [102430100] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '102430100' is not higher"), line)

    def test_lower_is_refused(self):
        for line in self.run_script("3.1.1", [102430000] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '102430000' is not higher"), line)

    def test_missing_is_refused(self):
        for line in self.run_script("3.1.1", [None] * 4).values():
            self.assertTrue(line.startswith("FAIL versionCode '' is not higher"), line)

    def test_each_apk_is_read(self):
        lines = self.run_script("3.1.1", [102430101, 102430100, 102430101, 102430000])
        self.assertEqual({k: v.split()[0] for k, v in lines.items()},
                         {"VDL-v3.1.1-all-devices.apk": "OK", "VDL-v3.1.1-arm64-v8a.apk": "FAIL",
                          "VDL-v3.1.1-armeabi-v7a.apk": "OK", "VDL-v3.1.1-x86_64.apk": "FAIL"})

    def test_older_releases_are_not_compared(self):
        # re-checking v3.1.0 itself, or an older release, must not demand a higher code
        self.assertEqual(self.run_script("3.1.0", [102430100] * 4), {})
        self.assertEqual(self.run_script("3.0.0", [102430000] * 4), {})
        self.assertEqual(self.run_script("2.9.0", [102420900] * 4), {})
        self.assertEqual(self.run_script("2.8.0", [102420800] * 4), {})


def elf(cls, machine):
    """The first 20 bytes of a little-endian ELF file: class (1 = 32-bit, 2 = 64-bit), machine."""
    return b"\x7fELF" + bytes([cls, 1, 1]) + bytes(9) + (3).to_bytes(2, "little") + machine.to_bytes(2, "little")


ARM64, ARM32, X86_64 = elf(2, 183), elf(1, 40), elf(2, 62)
RIGHT = {"arm64-v8a": ARM64, "armeabi-v7a": ARM32, "x86_64": X86_64}
APK_ABIS = {"all-devices": ["arm64-v8a", "armeabi-v7a", "x86_64"], "arm64-v8a": ["arm64-v8a"],
            "armeabi-v7a": ["armeabi-v7a"], "x86_64": ["x86_64"]}


def gz_tar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@unittest.skipUnless(shutil.which("bash") and shutil.which("unzip") and shutil.which("python3"),
                     "needs bash, unzip and python3")
class PackagingGuard(FakeToolsCase):
    """v2.9.0 RC: verify_release.sh refuses build-machine leftovers - bin/ launcher
    scripts and ELF files for another CPU type (a local build once packed an x86-64
    library into the 32-bit ARM bundle). Each fake APK is a correct one, except for
    what a test adds through `extra`."""

    def build(self, extra=None):
        """4 fake APKs; extra(apk_name, abi) -> additions: {"lib": {...}, "bundle": {...}, "app": {...},
        "zip": {raw entry: bytes}}."""
        apks = os.path.join(self.tmp, f"apks{len(os.listdir(self.tmp))}")
        os.makedirs(apks)
        for name, abis in APK_ABIS.items():
            app = {"main.pyc": b"x", "vdl_core.pyc": b"x"}
            with zipfile.ZipFile(os.path.join(apks, f"VDL-v2.9.0-{name}.apk"), "w") as z:
                z.writestr("badging.txt", badging("2.9.0", 102420900, abis))
                for abi in abis:
                    add = (extra or (lambda n, a: {}))(name, abi)
                    libs = {"libmain.so": RIGHT[abi], "libpython3.14.so": RIGHT[abi], **add.get("lib", {})}
                    for lib, data in libs.items():
                        z.writestr(f"lib/{abi}/{lib}", data)
                    bundle = {"_python_bundle/modules/_sqlite3.cpython-314.so": RIGHT[abi],
                              "_python_bundle/site-packages/idna/core.pyc": b"pyc", **add.get("bundle", {})}
                    z.writestr(f"lib/{abi}/libpybundle.so", gz_tar(bundle))
                    app.update(add.get("app", {}))
                    for entry, data in add.get("zip", {}).items():
                        z.writestr(entry, data)
                z.writestr("assets/private.tar", gz_tar(app))
        return apks

    def packaging(self, apks):
        env = dict(os.environ, BUILD_TOOLS=self.tools, HOME=self.tmp)
        run = subprocess.run(["bash", SCRIPT, "--dir", apks, "2.9.0"], capture_output=True, text=True,
                             env=env, timeout=120)
        lines, current = {}, None
        for line in re.sub(r"\x1b\[[0-9;]*m", "", run.stdout).splitlines():
            if line.startswith("== VDL-"):
                current = line[len("== VDL-v2.9.0-"):-len(".apk")]
            elif "packaging" in line:
                lines[current] = line.strip()
        self.assertEqual(set(lines), set(APK_ABIS), run.stdout + run.stderr)
        return lines

    def assert_only(self, lines, failing, *words):
        for name, line in lines.items():
            if name in failing:
                self.assertTrue(line.startswith("FAIL packaging:"), (name, line))
                for w in words:
                    self.assertIn(w, line, (name, line))
            else:
                self.assertTrue(line.startswith("OK   packaging"), (name, line))

    def test_clean_apks_pass(self):
        self.assert_only(self.packaging(self.build()), set())

    def test_bin_launcher_in_bundle_is_refused(self):
        script = b"#!/home/user/hostcwd/.buildozer/venv/bin/python\nfrom idna.cli import main\n"
        lines = self.packaging(self.build(lambda n, a: {"bundle": {"_python_bundle/site-packages/bin/idna": script}}))
        self.assert_only(lines, set(APK_ABIS), "site-packages/bin/idna", "host launcher/bin file")

    def test_host_x86_64_library_in_32bit_bundle_is_refused(self):
        leak = "_python_bundle/site-packages/650fdafa2468af73c11f__mypyc.so"
        lines = self.packaging(self.build(
            lambda n, a: {"bundle": {leak: X86_64}} if a == "armeabi-v7a" else {}))
        self.assert_only(lines, {"armeabi-v7a", "all-devices"}, "lib/armeabi-v7a/libpybundle.so:" + leak,
                         "not 32-bit ARM")

    def test_wrong_architecture_native_library_is_refused(self):
        lines = self.packaging(self.build(lambda n, a: {"lib": {"libaria2c.so": ARM32}} if a == "arm64-v8a" else {}))
        self.assert_only(lines, {"arm64-v8a", "all-devices"}, "lib/arm64-v8a/libaria2c.so", "not 64-bit ARM")

    def test_64bit_x86_vs_arm_is_told_apart(self):
        # same ELF class (64-bit), different machine: still refused
        lines = self.packaging(self.build(lambda n, a: {"lib": {"libSDL2.so": X86_64}} if a == "arm64-v8a" else {}))
        self.assert_only(lines, {"arm64-v8a", "all-devices"}, "libSDL2.so")

    def test_non_elf_file_in_lib_is_refused(self):
        lines = self.packaging(self.build(lambda n, a: {"lib": {"libfake.so": b"#!/bin/sh\n"}} if a == "x86_64" else {}))
        self.assert_only(lines, {"x86_64", "all-devices"}, "lib/x86_64/libfake.so", "not an ELF library")

    def test_elf_in_app_files_is_refused(self):
        lines = self.packaging(self.build(lambda n, a: {"app": {"helper.so": ARM64}}))
        self.assert_only(lines, set(APK_ABIS), "assets/private.tar:helper.so", "CPU-independent")

    def test_bin_in_app_files_is_refused(self):
        lines = self.packaging(self.build(lambda n, a: {"app": {"bin/tool": b"#!/usr/bin/python3\n"}}))
        self.assert_only(lines, set(APK_ABIS), "assets/private.tar:bin/tool")

    def test_a_folder_merely_named_like_bin_is_allowed(self):
        lines = self.packaging(self.build(lambda n, a: {"bundle": {
            "_python_bundle/site-packages/binascii_helpers/x.pyc": b"pyc",
            "_python_bundle/site-packages/pkg/bin.pyc": b"pyc"}}))
        self.assert_only(lines, set())

    def test_undeclared_cpu_folder_is_checked(self):
        # lib/x86_64/ inside the arm64 APK is not in its native-code line: still checked
        lines = self.packaging(self.build(lambda n, a: {"zip": {"lib/x86_64/libstray.so": ARM64}}
                                          if n == "arm64-v8a" else {}))
        self.assert_only(lines, {"arm64-v8a"}, "lib/x86_64/libstray.so", "not x86-64",
                         "lib/x86_64/libpybundle.so missing")

    def test_missing_bundle_fails_closed(self):
        apks = self.build()
        path = os.path.join(apks, "VDL-v2.9.0-x86_64.apk")
        with zipfile.ZipFile(path) as z:
            items = [(i, z.read(i)) for i in z.namelist() if i != "lib/x86_64/libpybundle.so"]
        with zipfile.ZipFile(path, "w") as z:
            for i, data in items:
                z.writestr(i, data)
        self.assert_only(self.packaging(apks), {"x86_64"}, "lib/x86_64/libpybundle.so missing")


FAKE_GH = """#!/bin/bash
# fake gh: 'release download' copies the APKs of $FAKE_RELEASE; 'api' prints its asset list
case "$1 $2" in
  "release download") dest=""; while [ $# -gt 0 ]; do [ "$1" = -D ] && dest="$2"; shift; done
                      cp "$FAKE_RELEASE"/*.apk "$dest"/ ;;
  "api repos/"*)      cat "$FAKE_RELEASE/assets.txt" ;;
  *) exit 1 ;;
esac
"""


@unittest.skipUnless(shutil.which("bash") and shutil.which("unzip") and shutil.which("sha256sum"),
                     "needs bash, unzip and sha256sum")
class PublishedDigest(FakeToolsCase):
    """v2.9.0 RC (owner decision on case N7): checking a PUBLISHED release, every APK
    must carry GitHub's SHA-256 digest, well-formed and equal to the file's; one
    missing or wrong digest fails the whole audit."""

    def release(self, digest_for):
        rel = os.path.join(self.tmp, f"rel{len(os.listdir(self.tmp))}")
        os.makedirs(rel)
        lines = []
        for name in NAMES:
            path = os.path.join(rel, f"VDL-v2.9.0-{name}.apk")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("badging.txt", badging("2.9.0", 102420900))
            with open(path, "rb") as f:
                real = "sha256:" + hashlib.sha256(f.read()).hexdigest()
            lines.append(f"VDL-v2.9.0-{name}.apk {os.path.getsize(path)} {digest_for(name, real)}")
        with open(os.path.join(rel, "assets.txt"), "w") as f:
            f.write("\n".join(lines) + "\n")
        gh = os.path.join(self.tmp, "bin", "gh")
        os.makedirs(os.path.dirname(gh), exist_ok=True)
        with open(gh, "w") as f:
            f.write(FAKE_GH)
        os.chmod(gh, 0o755)
        env = dict(os.environ, BUILD_TOOLS=self.tools, HOME=self.tmp, FAKE_RELEASE=rel,
                   PATH=os.path.dirname(gh) + os.pathsep + os.environ["PATH"])
        run = subprocess.run(["bash", SCRIPT, "v2.9.0"], capture_output=True, text=True, env=env, timeout=120)
        out = re.sub(r"\x1b\[[0-9;]*m", "", run.stdout)
        lines, current = {}, None
        for line in out.splitlines():
            if line.startswith("== VDL-"):
                current = line[len("== VDL-v2.9.0-"):-len(".apk")]
            elif "digest" in line:
                lines[current] = line.strip()
        self.assertNotEqual(run.returncode, 0)     # other checks fail on the fake APKs anyway
        return lines

    def test_matching_digests_pass(self):
        lines = self.release(lambda n, real: real)
        self.assertEqual(set(lines), set(NAMES))
        for line in lines.values():
            self.assertEqual(line, "OK   GitHub SHA-256 digest present and matches the file")

    def test_one_missing_digest_fails(self):
        lines = self.release(lambda n, real: "none" if n == "x86_64" else real)
        self.assertTrue(lines["x86_64"].startswith("FAIL GitHub digest missing or malformed ('none')"))
        self.assertTrue(all(lines[n].startswith("OK") for n in NAMES if n != "x86_64"), lines)

    def test_wrong_digest_fails(self):
        wrong = "sha256:" + "0" * 64
        lines = self.release(lambda n, real: wrong if n == "armeabi-v7a" else real)
        self.assertTrue(lines["armeabi-v7a"].startswith(f"FAIL GitHub digest {wrong} does not match"))

    def test_malformed_digests_fail(self):
        for bad in ["sha256:abc", "md5:" + "0" * 32, "SHA256:" + "A" * 64]:
            lines = self.release(lambda n, real, bad=bad: bad if n == "all-devices" else real)
            self.assertTrue(lines["all-devices"].startswith("FAIL GitHub digest missing or malformed"), (bad, lines))

    def test_local_mode_has_no_digest_line(self):
        # --dir (CI before publishing) has no GitHub digest to check yet
        apks = os.path.join(self.tmp, "local")
        os.makedirs(apks)
        for name in NAMES:
            with zipfile.ZipFile(os.path.join(apks, f"VDL-v2.9.0-{name}.apk"), "w") as z:
                z.writestr("badging.txt", badging("2.9.0", 102420900))
        env = dict(os.environ, BUILD_TOOLS=self.tools, HOME=self.tmp)
        run = subprocess.run(["bash", SCRIPT, "--dir", apks, "2.9.0"], capture_output=True, text=True, env=env, timeout=120)
        self.assertNotIn("digest", run.stdout)


if __name__ == "__main__":
    unittest.main()
