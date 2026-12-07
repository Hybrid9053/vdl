"""v2.9.0: the in-app updater's signer check, modern (signingInfo) and legacy
(GET_SIGNATURES, Android 9/10) paths.

VdlSignerCheck.java has no Android classes, so it is compiled and run on a plain
JVM here (skipped when no JDK is installed). The source checks make sure
VdlUpdater asks Android 9/10 for verified certificates and that nothing else of
the updater changed since v2.8.0 (those need git and the v2.8.0 tag)."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAVA_DIR = os.path.join(ROOT, "android_res", "java", "org", "vdlapp", "vdl")
UPDATER = os.path.join(JAVA_DIR, "VdlUpdater.java")
CHECK = os.path.join(JAVA_DIR, "VdlSignerCheck.java")
HARNESS = os.path.join(ROOT, "tests", "java", "SignerCheckHarness.java")

RELEASE = "ebb26f7a40b96203e240c9213bf31698fd47ec2c04ad94e6ad308761c4303941"   # VDL's release key
OTHER = "c590c09132f4" + "11" * 26                                                 # anyone else's key
OLD = "0a" * 32                                                                    # an earlier key (rotation)


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "no JDK installed")
class SignerDecision(unittest.TestCase):
    """The accept/refuse decision VdlUpdater.check() makes from the certificate lists."""

    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        subprocess.run(["javac", "-d", cls.out, CHECK, HARNESS], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def decide(self, sdk, modern, legacy, installed=RELEASE):
        def arg(v):
            return "null" if v is None else ",".join(v)
        r = subprocess.run(["java", "-cp", self.out, "org.vdlapp.vdl.SignerCheckHarness",
                            str(sdk), arg(modern), arg(legacy), installed],
                           check=True, capture_output=True, text=True)
        return r.stdout.strip()

    # --- modern path: signingInfo present (Android 11+, and 9/10 when filled)
    def test_modern_release_key_accepted(self):
        for sdk in (28, 29, 30, 34, 36):
            self.assertEqual(self.decide(sdk, [RELEASE], None), "ACCEPT", sdk)
            self.assertEqual(self.decide(sdk, [RELEASE], [RELEASE]), "ACCEPT", sdk)

    def test_modern_other_key_refused(self):
        for sdk in (28, 29, 34):
            self.assertEqual(self.decide(sdk, [OTHER], None), "REFUSE", sdk)
            # a matching legacy list must not rescue a foreign signingInfo
            self.assertEqual(self.decide(sdk, [OTHER], [RELEASE]), "REFUSE", sdk)

    def test_modern_rotation_history_uses_newest(self):
        self.assertEqual(self.decide(34, [OLD, RELEASE], None), "ACCEPT")
        self.assertEqual(self.decide(34, [RELEASE, OTHER], None), "REFUSE")

    def test_modern_empty_refused(self):
        self.assertEqual(self.decide(34, [], [RELEASE]), "REFUSE")
        self.assertEqual(self.decide(29, [], [RELEASE]), "REFUSE")

    def test_no_legacy_fallback_on_android_11_and_later(self):
        for sdk in (30, 33, 34, 36):
            self.assertEqual(self.decide(sdk, None, [RELEASE]), "REFUSE", sdk)

    # --- legacy path: Android 9/10 with signingInfo missing
    def test_legacy_release_key_accepted_on_android_9_and_10(self):
        for sdk in (28, 29):
            self.assertEqual(self.decide(sdk, None, [RELEASE]), "ACCEPT", sdk)

    def test_legacy_other_key_refused(self):
        for sdk in (28, 29):
            self.assertEqual(self.decide(sdk, None, [OTHER]), "REFUSE", sdk)

    def test_legacy_several_signers_refused(self):
        for sdk in (28, 29):
            self.assertEqual(self.decide(sdk, None, [RELEASE, OTHER]), "REFUSE", sdk)
            self.assertEqual(self.decide(sdk, None, [OTHER, RELEASE]), "REFUSE", sdk)

    def test_legacy_missing_or_empty_refused(self):
        for sdk in (28, 29):
            self.assertEqual(self.decide(sdk, None, None), "REFUSE", sdk)
            self.assertEqual(self.decide(sdk, None, []), "REFUSE", sdk)
            self.assertEqual(self.decide(sdk, None, ["EMPTY"]), "REFUSE", sdk)
            # two blank certificates must never count as "the same signer"
            self.assertEqual(self.decide(sdk, None, ["EMPTY"], installed="EMPTY"), "REFUSE", sdk)
        self.assertEqual(self.decide(34, ["EMPTY"], None, installed="EMPTY"), "REFUSE")

    def test_unsigned_install_never_matches(self):
        self.assertEqual(self.decide(29, None, [RELEASE], installed=""), "REFUSE")
        self.assertEqual(self.decide(34, [RELEASE], None, installed=""), "REFUSE")

    # --- Android 7/8: unchanged since 2.8.0 (legacy list, newest last)
    def test_before_android_9_unchanged(self):
        self.assertEqual(self.decide(26, None, [RELEASE]), "ACCEPT")
        self.assertEqual(self.decide(26, None, [OTHER]), "REFUSE")
        self.assertEqual(self.decide(24, None, None), "REFUSE")


class UpdaterSource(unittest.TestCase):
    def setUp(self):
        with open(UPDATER, encoding="utf-8") as f:
            self.src = f.read()

    def test_android_9_and_10_ask_for_verified_certificates(self):
        # GET_SIGNATURES makes Android 9/10 read and verify an APK file's certificates
        self.assertRegex(self.src, r"SDK_INT >= 28 && Build\.VERSION\.SDK_INT < 30\) flags \|= PackageManager\.GET_SIGNATURES")

    def test_check_keeps_every_other_rule(self):
        body = self.src[self.src.index("public static String check("):self.src.index("/** Hand the APK")]
        for rule in ('if (apk == null) return "The downloaded file is not a valid app"',
                     'if (!me.equals(apk.packageName)) return "The downloaded file is not VDL"',
                     'if (versionCode(apk) <= versionCode(installed)) return "The download is not newer than this VDL"',
                     'if (a.length == 0 || !VdlSignerCheck.sameSigners(a, b)) return "The download is not signed by VDL\'s author"'):
            self.assertIn(rule, body)

    def released(self, path):
        try:
            return subprocess.run(["git", "show", f"v2.8.0:{path}"], cwd=ROOT, check=True,
                                  capture_output=True, text=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")

    def test_only_the_signer_code_changed_since_2_8_0(self):
        old = self.released("android_res/java/org/vdlapp/vdl/VdlUpdater.java")
        # everything up to the helpers (check, install, listen) is as released apart
        # from the call of the moved sameSigners
        head = lambda s: s[:s.index("// ----- helpers")]
        self.assertEqual(head(self.src).replace("VdlSignerCheck.sameSigners", "sameSigners")
                         .replace("import java.security.MessageDigest;\n", "import java.security.MessageDigest;\nimport java.util.Arrays;\n"),
                         head(old))
        for name in ("installedInfo", "versionCode", "myCertificate"):
            m = re.compile(r"\n    [^\n]*\b" + name + r"\((?:Context|PackageManager|PackageInfo)[^{]*\{.*?\n    \}\n", re.S)
            self.assertEqual(m.search(self.src).group(0), m.search(old).group(0), name)

    def test_download_checks_unchanged_since_2_8_0(self):
        # size and SHA-256 are checked in Python; that file is byte-identical to 2.8.0's
        with open(os.path.join(ROOT, "vdl_update.py"), encoding="utf-8") as f:
            self.assertEqual(f.read(), self.released("vdl_update.py"))


if __name__ == "__main__":
    unittest.main()
