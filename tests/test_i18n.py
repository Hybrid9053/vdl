"""
v2.9.0 WP5: translation plumbing, English only.

* tr() returns the English text unchanged when no catalogue is loaded, fills
  {placeholders}, and falls back to English for a missing or broken
  translation;
* every tr() call passes one plain string literal (no f-string, no variable)
  and named placeholders that match the text exactly, so every text can be
  collected and translated;
* locale/en.json is up to date with the code (tools/extract_strings.py);
* the tr() normaliser used by tests/test_root_split.py undoes tr() exactly
  and nothing else;
* the files kept out of WP5 (the updater and the player, by the owner's
  decision) are untouched, and 2.9 ships no catalogue.
"""

import ast
import json
import os
import string
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, HERE)
import extract_strings  # noqa: E402
import vdl_i18n  # noqa: E402
from i18n_norm import untranslate  # noqa: E402
from vdl_i18n import tr  # noqa: E402

# Kept English-only in 2.9 (owner's decision, WP5): the updater and the player stay
# byte for byte v2.8.0's. The engine (vdl_core.py), the Android glue and the CLI are
# not in the WP5 plan either.
NOT_IN_SCOPE_UNCHANGED = ["vdl_update.py", "vdl_player.py"]
NOT_IN_SCOPE = NOT_IN_SCOPE_UNCHANGED + ["vdl_core.py", "vdl_android.py", "vdl.py"]


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def all_tr_calls():
    """(where, call) for every tr() call in SCOPE and in the KV rules."""
    out = []
    for name in extract_strings.SCOPE:
        out += [(f"{name}:{c.lineno}", c) for c in extract_strings.tr_calls(ast.parse(read(name)))]
    for number, prop, expr in extract_strings.kv_rules():
        out += [(f"vdl_ui.KV line {number} ({prop})", c) for c in extract_strings.tr_calls(expr)]
    return out


class Tr(unittest.TestCase):
    def tearDown(self):
        vdl_i18n.set_language("en")

    def test_english_is_unchanged(self):
        for text in ("Library", "Nothing in progress.\nAdd links in Collect.", "50% done", "", "  -  "):
            self.assertIs(tr(text), text)
        self.assertEqual(vdl_i18n.language(), "en")

    def test_placeholders(self):
        self.assertEqual(tr("{n} queued", n=3), "3 queued")
        self.assertEqual(tr("{p:>3}% of {total}", p=7, total="1 GB"), "  7% of 1 GB")
        self.assertEqual(tr("{x!r}", x="a"), "'a'")
        self.assertEqual(tr("{{literal}} {n}", n=1), "{literal} 1")

    def test_a_catalogue_translates_and_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "xx.json"), "w", encoding="utf-8") as f:
                json.dump({"Library": "Maktaba", "{n} queued": "{n} zinasubiri", "Broken {n}": "Imevunjika {m}",
                           "Empty": ""}, f)
            self.assertTrue(vdl_i18n.set_language("xx", d))
            self.assertEqual(vdl_i18n.language(), "xx")
            self.assertEqual(tr("Library"), "Maktaba")
            self.assertEqual(tr("{n} queued", n=2), "2 zinasubiri")
            self.assertEqual(tr("Not translated"), "Not translated")
            self.assertEqual(tr("Broken {n}", n=1), "Broken 1")     # bad placeholder: English
            self.assertEqual(tr("Empty"), "Empty")                  # empty entry: English
            self.assertTrue(vdl_i18n.set_language("en"))
            self.assertEqual(tr("Library"), "Library")

    def test_missing_or_bad_catalogue_means_english(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(vdl_i18n.set_language("zz", d))
            with open(os.path.join(d, "bad.json"), "w") as f:
                f.write("[1, 2")
            self.assertFalse(vdl_i18n.set_language("bad", d))
            with open(os.path.join(d, "list.json"), "w") as f:
                f.write("[1, 2]")
            self.assertFalse(vdl_i18n.set_language("list", d))
        self.assertEqual(vdl_i18n.language(), "en")
        self.assertEqual(tr("Library"), "Library")

    def test_no_kivy(self):
        tree = ast.parse(read("vdl_i18n.py"))
        modules = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        modules |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertNotIn("kivy", modules)


class EveryTextCanBeTranslated(unittest.TestCase):
    def test_tr_gets_one_literal_and_matching_named_placeholders(self):
        for where, call in all_tr_calls():
            with self.subTest(where=where):
                self.assertEqual(len(call.args), 1, "tr() takes the text as its only positional argument")
                text = call.args[0]
                self.assertTrue(isinstance(text, ast.Constant) and isinstance(text.value, str),
                                f"tr() needs a plain string literal, not {ast.unparse(text)[:60]}")
                names = [k.arg for k in call.keywords]
                self.assertNotIn(None, names, "no **kwargs: every placeholder is named")
                fields = {f for _, f, _, _ in string.Formatter().parse(text.value) if f is not None}
                self.assertNotIn("", fields, "placeholders need names, not {}")
                self.assertEqual(fields, set(names), "placeholders and keywords must match")

    def test_en_json_is_up_to_date(self):
        with open(extract_strings.EN_JSON, encoding="utf-8") as f:
            self.assertEqual(f.read(), extract_strings.render(),
                             "locale/en.json is out of date - run tools/extract_strings.py")


class Normaliser(unittest.TestCase):
    """tests/test_root_split.py compares code with v2.8.0 after undoing tr(); it must undo nothing else."""

    def same(self, new, old):
        return ast.dump(untranslate(ast.parse(new))) == ast.dump(ast.parse(old))

    def test_undoes_tr_exactly(self):
        self.assertTrue(self.same('say(tr("Library"))', 'say("Library")'))
        self.assertTrue(self.same('x = tr("{n} queued", n=queued)', 'x = f"{queued} queued"'))
        self.assertTrue(self.same('x = tr("{s}/s", s=human(a.b))', 'x = f"{human(a.b)}/s"'))
        self.assertTrue(self.same('x = tr("{p:>3}% {q!r}", p=pct, q=k)', 'x = f"{pct:>3}% {k!r}"'))
        self.assertTrue(self.same('x = tr("a {n} b " "c", n=n)', 'x = f"a {n} b " "c"'))
        self.assertTrue(self.same('x = tr("{{x}} {n}", n=n)', 'x = f"{{x}} {n}"'))
        self.assertTrue(self.same('x = tr("A") if c else tr("B") + y', 'x = "A" if c else "B" + y'))

    def test_any_other_change_still_differs(self):
        self.assertFalse(self.same('say(tr("Library "))', 'say("Library")'))
        self.assertFalse(self.same('x = tr("{n} queued", n=other)', 'x = f"{queued} queued"'))
        self.assertFalse(self.same('x = tr("{n} queued", n=queued, m=1)', 'x = f"{queued} queued"'))
        self.assertFalse(self.same('x = tr("{n} queued")', 'x = f"{queued} queued"'))
        self.assertFalse(self.same('x = tr(text)', 'x = text'))
        self.assertFalse(self.same('x = tr(f"{n} queued")', 'x = f"{n} queued"'))
        self.assertFalse(self.same('x = tr("A", **kw)', 'x = "A"'))
        self.assertFalse(self.same('x = other("A")', 'x = "A"'))


class OutOfScope(unittest.TestCase):
    def test_kept_out_of_wp5(self):
        for name in NOT_IN_SCOPE:
            with self.subTest(file=name):
                self.assertNotIn("vdl_i18n", read(name))
                self.assertFalse(extract_strings.tr_calls(ast.parse(read(name))))

    def test_updater_and_player_are_v280s(self):
        for name in NOT_IN_SCOPE_UNCHANGED:
            try:
                old = subprocess.run(["git", "show", f"v2.8.0:{name}"], cwd=ROOT, capture_output=True,
                                     text=True, check=True).stdout
            except (OSError, subprocess.CalledProcessError):
                self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
            with self.subTest(file=name):
                self.assertEqual(read(name), old)

    def test_no_catalogue_in_the_apk(self):
        # 2.9 is English only: locale/ stays in the repository (owner's decision, WP5)
        spec = read("buildozer.spec")
        exts = next(line for line in spec.splitlines() if line.startswith("source.include_exts"))
        self.assertNotIn("json", exts.split("=", 1)[1].split(","))


if __name__ == "__main__":
    unittest.main()
