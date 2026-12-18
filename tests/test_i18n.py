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
  decision) are untouched, and 2.9 ships no catalogue;
* identifier strings stay English (owner's decision, WP5): texts that are
  compared, used as keys, saved in settings or the history database, or
  passed as action names never go through tr() - test_root_split cannot see
  such a mistake, because it undoes tr() before comparing.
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

# The one deliberate change to the player since v2.8.0 (v3.0 Phase 3 group B, WP4,
# approved by the owner on 9 Dec 2026): the player screen gets the Library picture
# to show for audio, as one more plain-string extra. Nothing else in vdl_player.py may
# change, and it stays English-only (it has no texts of its own).
V30_PLAYER_CHANGES = (
    ('                  share_uri=None):\n',
     '                  share_uri=None, artwork=""):\n'),
    ('    subtitles: [{"path", "language", "label"}]\n    """\n',
     '    subtitles: [{"path", "language", "label"}]\n'
     '    artwork: the Library picture, shown for audio (v3.0; "" when there is none)\n    """\n'),
    ('        "share_uri": share_uri or "",\n    }\n',
     '        "share_uri": share_uri or "",\n'
     '        "artwork": artwork if artwork and "\\n" not in artwork and os.path.isfile(artwork) else "",\n'
     '    }\n'),
)


def approved_player_change(v280):
    for old, new in V30_PLAYER_CHANGES:
        assert v280.count(old) == 1, old
        v280 = v280.replace(old, new)
    return v280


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


# v3.0 milestones (each approved): new KV lines are added only inside marked
# blocks; everything outside them must still be v2.8.0's.
V30_BEGIN = "# v3.0 Phase 1 (data safety) - begin"
V30_END = "# v3.0 Phase 1 (data safety) - end"
V30_PLAN_BEGIN = "# v3.0 Phase 2 (plan) - begin"
V30_PLAN_END = "# v3.0 Phase 2 (plan) - end"
V31_LIVE_BEGIN = "# v3.1 (live) - begin"
V31_LIVE_END = "# v3.1 (live) - end"
V311_PHOTOS_BEGIN = "# v3.1.1 (photos) - begin"
V311_PHOTOS_END = "# v3.1.1 (photos) - end"
V30_MARKS = {V30_BEGIN: V30_END, V30_PLAN_BEGIN: V30_PLAN_END, V31_LIVE_BEGIN: V31_LIVE_END,
             V311_PHOTOS_BEGIN: V311_PHOTOS_END}


def without_v30_blocks(kv, only=None):
    """kv without the v3.0 blocks (all of them, or only the one starting with `only`)."""
    out, inside = [], None
    for line in kv.splitlines():
        mark = line.strip()
        if mark in V30_MARKS and (only is None or mark == only):
            assert inside is None, "nested v3.0 block"
            inside = mark
        elif inside is not None and mark == V30_MARKS[inside]:
            inside = None
        elif mark in V30_MARKS.values() and inside is None and (only is None or mark == V30_MARKS[only]):
            raise AssertionError("v3.0 block end without begin")
        elif inside is None:
            out.append(line)
    assert inside is None, "v3.0 block not closed"
    return "\n".join(out)


def block_texts(kv, begin):
    """The visible-text lines (text: ...) inside one milestone's blocks, in order."""
    out, inside = [], False
    for line in kv.splitlines():
        mark = line.strip()
        if mark == begin:
            inside = True
        elif mark == V30_MARKS[begin]:
            inside = False
        elif inside and mark.startswith("text:"):
            out.append(mark)
    return out


class V30Blocks(unittest.TestCase):
    def test_blocks_are_removed_exactly(self):
        kv = "a:\n    " + V30_BEGIN + "\n    b: 1\n    " + V30_END + "\n    c: 2"
        self.assertEqual(without_v30_blocks(kv), "a:\n    c: 2")
        kv2 = "a:\n    " + V30_PLAN_BEGIN + "\n    b: 1\n    " + V30_PLAN_END + "\n    c: 2"
        self.assertEqual(without_v30_blocks(kv2), "a:\n    c: 2")
        both = kv + "\n" + kv2
        self.assertEqual(without_v30_blocks(both, only=V30_PLAN_BEGIN), kv + "\na:\n    c: 2")

    def test_an_unclosed_block_is_refused(self):
        with self.assertRaises(AssertionError):
            without_v30_blocks("a:\n    " + V30_BEGIN + "\n    b: 1")
        with self.assertRaises(AssertionError):
            without_v30_blocks("a:\n    " + V30_PLAN_BEGIN + "\n    b: 1")
        with self.assertRaises(AssertionError):
            without_v30_blocks("a:\n    " + V30_BEGIN + "\n    b: 1\n    " + V30_PLAN_END)

    def test_the_blocks_hold_only_the_data_safety_additions(self):
        self.assertEqual(block_texts(extract_strings.kv_source(), V30_BEGIN), [
            "text: ''",
            "text: tr('Back up Library')",
            "text: tr('Restore from a backup')",
            # (v3.0 Phase 2 adds "Plan" to this sentence: the Plan is in the backup too)
            'text: tr("A backup is one file with your Library list, Spaces, Plan, playback positions and '
            'settings - not the downloaded files themselves. VDL never uploads it.") if root.has_history else ""'])

    def test_the_plan_blocks_hold_only_the_plan_additions(self):
        self.assertEqual(block_texts(extract_strings.kv_source(), V30_PLAN_BEGIN), [
            "text: tr('Later')",
            "text: root.sub",
            "text: root.action_label",
            "text: root.action2_label",
            "text: tr('Plan')",
            "text: tr('Plan')"])


class V31LiveBlocks(unittest.TestCase):
    def test_the_live_blocks_hold_only_the_live_tv_entries(self):
        self.assertEqual(block_texts(extract_strings.kv_source(), V31_LIVE_BEGIN), [
            "text: tr('Live TV')",
            "text: tr('Live TV')"])


class V311PhotoBlocks(unittest.TestCase):
    def test_the_photo_block_holds_only_the_photos_chip(self):
        self.assertEqual(block_texts(extract_strings.kv_source(), V311_PHOTOS_BEGIN), [
            "text: root.chip_labels[5] if len(root.chip_labels) > 5 else tr('Photos')"])


class KvSameAsV280(unittest.TestCase):
    def test_kv_shows_v280s_texts(self):
        try:
            released = subprocess.run(["git", "show", "v2.8.0:vdl_ui.py"], cwd=ROOT, capture_output=True,
                                      text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        old_kv = next(n.value.value for n in ast.parse(released).body
                      if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "KV")
        new_kv = without_v30_blocks(extract_strings.kv_source())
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


# Identifier strings: the code compares them, uses them as keys or saves them, so they
# must stay English (translating them would break row buttons, settings or history).
# Calls whose arguments are identifiers or are saved:
ID_CALLS = {"_act", "row_action", "library_action", "collect_action", "_play_safely", "put"}
# names and dict keys that hold an action identifier (row buttons, Collect rows)
ID_NAMES = {"a1", "a2"}
ID_DICT_KEYS = {"action", "action2"}
# label tables whose texts are saved in settings or mapped back to keys
ID_TABLES = {"PLAYER_LABELS", "PLAYER_KEYS", "SUB_MODE_LABELS", "SUB_MODE_KEYS", "SUB_LANG_CHOICES",
             "QUALITY_LABELS", "PARALLEL_LABELS", "ORDER"}
# Root properties that hold a setting label, a category or a tab key
ID_ROOT_ATTRS = {"tab", "player_label", "player_values", "subtitle_mode_label", "subtitle_mode_values",
                 "subtitle_langs_label", "subtitle_langs_values", "quality_label", "parallel_label",
                 "chip_labels"}


def with_parents(tree):
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            child._parent = parent
    return tree


def ancestors(node):
    while getattr(node, "_parent", None) is not None:
        node = node._parent
        yield node


def call_name(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def is_history_call(call):
    """self.history.x(...) or history.x(...): a write to (or read of) the database."""
    f = call.func
    if not isinstance(f, ast.Attribute):
        return False
    owner = f.value
    return ((isinstance(owner, ast.Name) and owner.id == "history")
            or (isinstance(owner, ast.Attribute) and owner.attr == "history"))


def identifier_use(call):
    """Why this tr() call sits where only an identifier belongs, or None."""
    child = call
    for node in ancestors(call):
        if isinstance(node, ast.Compare):
            return "compared"
        if isinstance(node, ast.Dict):
            if any(child is k for k in node.keys if k is not None):
                return "a dict key"
            for k, v in zip(node.keys, node.values):
                if child is v and isinstance(k, ast.Constant) and k.value in ID_DICT_KEYS:
                    return f"the {k.value!r} of a row"
        if isinstance(node, ast.Subscript) and child is node.slice:
            return "a subscript key"
        if isinstance(node, ast.Call) and child is not node.func:
            if call_name(node) in ID_CALLS:
                return f"passed to {call_name(node)}()"
            if is_history_call(node):
                return "written to the history database"
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = set()
            for t in targets:
                names |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
                names |= {n.attr for n in ast.walk(t) if isinstance(n, ast.Attribute)}
            if names & (ID_NAMES | ID_TABLES | ID_ROOT_ATTRS):
                return f"assigned to {sorted(names & (ID_NAMES | ID_TABLES | ID_ROOT_ATTRS))}"
            break
        if isinstance(node, ast.stmt):
            break
        child = node
    return None


class IdentifiersStayEnglish(unittest.TestCase):
    def test_no_tr_where_an_identifier_belongs(self):
        for name in extract_strings.SCOPE:
            tree = with_parents(ast.parse(read(name)))
            for call in extract_strings.tr_calls(tree):
                with self.subTest(where=f"{name}:{call.lineno}"):
                    self.assertIsNone(identifier_use(call), ast.get_source_segment(read(name), call))

    def test_the_guard_finds_each_kind_of_mistake(self):
        bad = ['if action == tr("Pause"): pass',
               'x = {tr("Play"): 1}',
               'x = LABELS[tr("All")]',
               'self._act(key, tr("Open with"))',
               'self.store.put("settings", parallel=tr("3 at a time"))',
               'self.history.transition(i, s, detail=tr("by user"))',
               'a1, s1, a2 = tr("Retry"), "primary", "Remove"',
               'rows.append({"action": tr("Get"), "text": t})',
               'PLAYER_LABELS = {"vdl": tr("In VDL")}',
               'player_label = StringProperty(tr("In VDL"))',
               'self.quality_label = tr("Best available")']
        good = ['self.say(tr("Removed"))', 'x = {"text": tr("Get")}', 'title_text = tr("Collect")',
                'buttons.append((tr("Play"), lambda: self._act(key, "Play"), "primary"))']
        for src in bad + good:
            tree = with_parents(ast.parse(src))
            found = [identifier_use(c) for c in extract_strings.tr_calls(tree)]
            with self.subTest(src=src):
                self.assertEqual(any(found), src in bad, found)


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
                self.assertEqual(read(name), approved_player_change(old) if name == "vdl_player.py" else old)

    def test_no_catalogue_in_the_apk(self):
        # 2.9 is English only: locale/ stays in the repository (owner's decision, WP5)
        spec = read("buildozer.spec")
        exts = next(line for line in spec.splitlines() if line.startswith("source.include_exts"))
        self.assertNotIn("json", exts.split("=", 1)[1].split(","))


if __name__ == "__main__":
    unittest.main()
