"""
v2.9.0 WP5: translation plumbing, English only.

* tr() returns the English text unchanged when no catalogue is loaded, fills
  {placeholders}, and falls back to English for a missing or broken
  translation;
* no user-visible literal in a KV text rule (text, hint_text, title, sub)
  is left without tr(), except names that are never translated;
* every KV rule still shows exactly v2.8.0's text: a changed rule is
  evaluated for each true/false combination of the values it reads and
  must give v2.8.0's string, and every other KV line is unchanged (the GUI
  snapshots record Root's properties, not the texts written in KV);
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
import itertools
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

# KV properties whose value the user reads
KV_VISIBLE = ("text", "hint_text", "title", "sub")
# names, not words: the same in every language
KV_NOT_TRANSLATED = {"VDL", "GitHub  -  @Hybrid9053", "LinkedIn  -  Ibrahim Abdalla Sharif"}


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


class KvRules(unittest.TestCase):
    def test_kv_imports_tr(self):
        self.assertIn("#:import tr vdl_i18n.tr", extract_strings.kv_source().splitlines())

    def test_every_visible_kv_literal_is_wrapped(self):
        rules = [r for r in extract_strings.kv_rules() if r[1] in KV_VISIBLE]
        self.assertGreater(len(rules), 100)          # the parser still finds the rules
        for number, prop, expr in rules:
            wrapped = {id(c.args[0]) for c in extract_strings.tr_calls(expr) if c.args}
            for node in ast.walk(expr):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and any(ch.isalpha() for ch in node.value) and id(node) not in wrapped):
                    with self.subTest(line=number, prop=prop):
                        self.assertIn(node.value, KV_NOT_TRANSLATED,
                                      f"KV line {number}: {prop}: {node.value!r} is not wrapped in tr()")


class FakeRoot:
    """root.<name> as a marker string, or a falsy value, so a KV rule can be evaluated outside Kivy."""

    def __init__(self, falsy=()):
        self._falsy = set(falsy)

    def __getattr__(self, name):
        return "" if name in self._falsy else f"<{name}>"


class KvSameAsV280(unittest.TestCase):
    def test_kv_shows_v280s_texts(self):
        try:
            released = subprocess.run(["git", "show", "v2.8.0:vdl_ui.py"], cwd=ROOT, capture_output=True,
                                      text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        old_kv = next(n.value.value for n in ast.parse(released).body
                      if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "KV")
        new_kv = extract_strings.kv_source()
        new_lines = [line for line in new_kv.splitlines() if line != "#:import tr vdl_i18n.tr"]
        old_lines = old_kv.splitlines()
        self.assertEqual(len(new_lines), len(old_lines))
        changed = 0
        for number, (new, old) in enumerate(zip(new_lines, old_lines), 1):
            if new == old:
                continue
            changed += 1
            m_new, m_old = extract_strings.KV_RULE.match(new), extract_strings.KV_RULE.match(old)
            with self.subTest(line=number, old=old.strip()):
                self.assertTrue(m_new and m_old, "only property rules may change")
                self.assertEqual(m_new.group(1, 2), m_old.group(1, 2), "same indent and property")
                self.assertIn(m_new.group(2), KV_VISIBLE)
                e_new = ast.parse(m_new.group(3).strip(), mode="eval")
                e_old = ast.parse(m_old.group(3).strip(), mode="eval")
                names = sorted({n.attr for n in ast.walk(e_old)
                                if isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "root"})
                for falsy in itertools.chain.from_iterable(
                        itertools.combinations(names, k) for k in range(len(names) + 1)):
                    env = {"root": FakeRoot(falsy), "tr": tr}
                    got = eval(compile(e_new, "<kv>", "eval"), env)
                    want = eval(compile(e_old, "<kv>", "eval"), {"root": FakeRoot(falsy)})
                    self.assertEqual(got, want, f"with {falsy or 'nothing'} falsy")
        self.assertGreater(changed, 0)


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
