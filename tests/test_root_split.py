"""
v2.9.0 WP4: Root (main.py) is split into screen-area mixins, unchanged.

Root inherits plain mixin classes (vdl_dialogs.py, vdl_ctl_*.py) that hold
methods moved word for word from v2.8.0's Root. These tests prove:

* the same methods: Root plus its mixins has exactly v2.8.0 Root's methods,
  each statement for statement v2.8.0's (decorators included); git tag
  v2.8.0 needed, skipped without it (shallow CI checkout);
* every method is defined once (no name in two classes, so the method
  resolution order can never pick a different one);
* the mixins are plain: no base class, no __init__, no class attributes, no
  super() - nothing to initialise, and Root's Kivy properties stay on Root;
* every global name a moved method uses (decorators included) exists in its
  new module (a missing import would only fail when the method runs);
* no mixin imports main (main.py runs as __main__: importing it again would
  start a second copy) and the mixin modules import each other without cycles;
* every module-level name of v2.8.0's main.py is still a name of main.py, so
  `main.X` keeps working for anything that uses it; constants moved to a
  mixin module (imported back into main) are still v2.8.0's, defined once.

From WP5 (translation plumbing) the code is compared after undoing tr():
tr("Library") counts as "Library" and tr("{n} queued", n=q) as f"{q} queued"
(tests/i18n_norm.py, itself tested in tests/test_i18n.py). Any other change
still fails.
"""

import ast
import builtins
import os
import subprocess
import symtable
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from i18n_norm import untranslate  # noqa: E402


def read(name):
    with open(os.path.join(ROOT, name)) as f:
        return f.read()


def v280_main():
    try:
        return subprocess.run(["git", "show", "v2.8.0:main.py"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def class_node(tree, name):
    return next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)


def methods(cls):
    return {n.name: n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def top_level_names(tree):
    names = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.Assign):
            names |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            names.add(n.target.id)
        elif isinstance(n, ast.Import):
            names |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names |= {a.asname or a.name for a in n.names}
    return names


def mixins():
    """[(module, class name, ast.ClassDef)] in Root's base order (without BoxLayout)."""
    tree = ast.parse(read("main.py"))
    where = {}
    for n in tree.body:
        if isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                where[a.asname or a.name] = n.module
    out = []
    for base in class_node(tree, "Root").bases:
        name = ast.unparse(base)
        if name == "BoxLayout":
            continue
        module = where[name]
        out.append((module, name, class_node(ast.parse(read(module + ".py")), name)))
    return out


def all_root_methods():
    """name -> [(owner, FunctionDef)] for Root's own methods and its mixins'."""
    found = {}
    owners = [("main.Root", class_node(ast.parse(read("main.py")), "Root"))]
    owners += [(f"{m}.{c}", node) for m, c, node in mixins()]
    for owner, node in owners:
        for name, fn in methods(node).items():
            found.setdefault(name, []).append((owner, fn))
    return found


def global_names_used(module_source, filename, class_name):
    """Global names read by the methods of class_name (lambdas and nested functions included)."""
    table = symtable.symtable(module_source, filename, "exec")
    cls = next(c for c in table.get_children() if c.get_name() == class_name)
    used = set()

    def walk(t):
        for s in t.get_symbols():
            if s.is_global() and s.is_referenced():
                used.add(s.get_name())
        for c in t.get_children():
            walk(c)
    for child in cls.get_children():
        walk(child)
    # decorators (e.g. @mainthread) are read in the class body, not in the method
    tree = ast.parse(module_source)
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    for fn in methods(node).values():
        for d in fn.decorator_list:
            used |= {n.id for n in ast.walk(d) if isinstance(n, ast.Name)}
    return used


# v3.0 Phase 1 (data safety, approved milestone). New Root methods, each in
# the module named; none of them existed in v2.8.0.
ADDED_IN_V30 = {
    "_confirm_danger": "vdl_dialogs",
    **{name: "vdl_ctl_storage" for name in (
        "_settings_file", "_backup_dir", "_app_backup_dir", "_backup_dir_is_temporary", "_backup_where",
        "backup_library",
        "_backup_done", "_open_backup", "restore_library", "_pick_backup", "_forget_picked",
        "_check_backup", "_restore_problem", "_confirm_restore", "_do_restore", "confirm_delete_file",
        "_delete_file", "refresh_storage_info")},
    # v3.0 Phase 2 (the Plan, approved milestone): Continue / Up next / Done
    **{name: "vdl_ctl_plan" for name in (
        "_in_plan", "_plan_keeps", "_plan_activity_items", "_plan_has_links", "_plan_main_file", "_plan_entries", "_plan_job", "_plan_row", "refresh_plan", "_plan_empty",
        "_plan_widget", "_plan_tick", "plan_search", "plan_toggle_done", "plan_show_more", "_plan_entry",
        "plan_action", "_plan_play", "_plan_download", "plan_menu", "_plan_button", "plan_from_library",
        "collect_later")},
    # v3.0 Phase 3 (media experience, approved): Download again, file re-check,
    # positions shown when they arrive, Subtitles from the Plan
    **{name: "vdl_ctl_plan" for name in ("download_again", "_plan_has_subtitles", "_plan_subtitles")},
    **{name: "vdl_ctl_library" for name in ("recheck_files", "_redraw_open_screen")},
}
# The one v2.8.0 method that changes: the Library item menu gains "Delete file"
# and says more plainly that "Remove from Library" keeps the file. Undoing
# exactly those two edits must give v2.8.0's method back.
V30_DELETE_FILE_TEST = "exists and self.history is not None"
V30_REMOVE_NOTE = ("Only the entry is removed from your Library. The file stays on your device.",
                   "The file itself is kept.")


class _UndoV30(ast.NodeTransformer):
    def visit_If(self, node):
        if ast.unparse(node.test) == V30_DELETE_FILE_TEST:
            return None
        return self.generic_visit(node)

    def visit_Constant(self, node):
        if node.value == V30_REMOVE_NOTE[0]:
            return ast.copy_location(ast.Constant(V30_REMOVE_NOTE[1]), node)
        return node


# v3.0 Phase 2 (the Plan): seven v2.8.0 methods gain exactly one statement each,
# and the Library's Continue Watching strip reads the Plan's list
# (Store.plan_continue) instead of Store.continue_watching. Removing those
# statements and naming continue_watching again must give v2.8.0's methods back.
V30_PLAN_IFS = {
    "name == 'plan'",                                                    # show_tab: build the Plan
    "self.tab == 'plan'",                                                # _refresh: keep it current
    "self._plan_keeps(job.item_id)",                                     # _forget: keep planned items
    "items and self.history.schema_version >= vdl_store.PLAN_SCHEMA",    # _restore_history: not cleared ones
    "not added and self._plan_has_links(urls)",                          # collect_links: say it is in the Plan
    "self.history is not None and entry.get('state') == vdl_store.DONE",  # _item_actions: Add to Up next
}


class _UndoV30Plan(_UndoV30):
    def visit_If(self, node):
        if ast.unparse(node.test) in V30_PLAN_IFS:
            return None
        return super().visit_If(node)

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if node.attr == "plan_continue":
            node.attr = "continue_watching"
        return node


# v3.0 Phase 3 (media experience): five v2.8.0 methods gain exactly one
# statement each. Removing them (an added "elif" keeps the rest of its chain)
# must give v2.8.0's methods back.
V30_PHASE3_IFS = {
    "action == 'Get again'",                                                          # library_action
    "not exists and isinstance(entry, dict) and vdl_plan.can_download_again(entry)",  # _item_actions
    "missing and isinstance(entry, dict) and vdl_plan.can_download_again(entry)",     # _refresh_library
    "name in ('library', 'plan')",                                                    # show_tab: re-check files
}
# v3.1 (Live TV, its own destination): show_tab gains one statement that asks
# the Live TV screen to refresh itself (Live TV keeps its state in LiveView).
V31_LIVE_IFS = {"name == 'live'"}
V30_PHASE3_IFS = V30_PHASE3_IFS | V31_LIVE_IFS
V30_PHASE3_CALLS = {"self._redraw_open_screen()"}                                     # apply_player_results


class _UndoV30Phase3(_UndoV30Plan):
    def visit_If(self, node):
        if ast.unparse(node.test) in V30_PHASE3_IFS:
            self.generic_visit(node)
            return node.orelse
        return super().visit_If(node)

    def visit_Expr(self, node):
        if ast.unparse(node) in V30_PHASE3_CALLS:
            return None
        return self.generic_visit(node)

    def visit_keyword(self, node):
        # group B (WP4): _play_in_vdl also sends the Library picture to the player
        return None if node.arg == "artwork" else self.generic_visit(node)


CHANGED_IN_V30 = {name: _UndoV30Phase3 for name in
                  ("_item_actions", "show_tab", "_refresh", "_forget", "_refresh_continue",
                   "_restore_history", "collect_links", "library_action", "_refresh_library",
                   "apply_player_results", "_play_in_vdl")}


class SameMethodsAsV280(unittest.TestCase):
    def test_every_method_is_v280s(self):
        released = v280_main()
        if released is None:
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        old = methods(class_node(ast.parse(released), "Root"))
        now = all_root_methods()
        self.assertFalse(set(ADDED_IN_V30) & set(old), "a v3.0 addition already existed in v2.8.0")
        self.assertEqual(sorted(set(now) - set(ADDED_IN_V30)), sorted(old),
                         "Root's method names differ from v2.8.0 (plus the listed v3.0 additions)")
        for name, module in ADDED_IN_V30.items():
            with self.subTest(added=name):
                (owner, _), = now[name]
                self.assertTrue(owner.startswith(module + "."), f"{name} is in {owner}")
        for name, fn in old.items():
            with self.subTest(method=name):
                (owner, new), = now[name]
                new = untranslate(new)
                if name in CHANGED_IN_V30:
                    new = ast.fix_missing_locations(CHANGED_IN_V30[name]().visit(new))
                self.assertEqual(ast.dump(new), ast.dump(fn), f"{name} ({owner}) changed")

    def test_root_class_body_otherwise_unchanged(self):
        # the Kivy properties and class attributes stay on Root, exactly as in v2.8.0
        released = v280_main()
        if released is None:
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        attrs = lambda cls: [ast.dump(untranslate(n)) for n in cls.body if not isinstance(n, ast.FunctionDef)]  # noqa: E731
        self.assertEqual(attrs(class_node(ast.parse(read("main.py")), "Root")),
                         attrs(class_node(ast.parse(released), "Root")))


class DefinedOnce(unittest.TestCase):
    def test_no_method_in_two_classes(self):
        twice = {n: [o for o, _ in v] for n, v in all_root_methods().items() if len(v) > 1}
        self.assertFalse(twice, f"defined more than once: {twice}")

    def test_bases_are_the_mixins_then_boxlayout(self):
        bases = [ast.unparse(b) for b in class_node(ast.parse(read("main.py")), "Root").bases]
        self.assertEqual(bases[-1], "BoxLayout")
        self.assertEqual(bases[:-1], [c for _, c, _ in mixins()])
        self.assertEqual(len(set(bases)), len(bases))


class PlainMixins(unittest.TestCase):
    def test_nothing_to_initialise(self):
        for module, name, node in mixins():
            with self.subTest(mixin=name):
                self.assertEqual(node.bases, [], "a mixin has no base class")
                self.assertEqual(node.keywords, [])
                self.assertEqual(node.decorator_list, [])
                for item in node.body:
                    docstring = isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)
                    self.assertTrue(isinstance(item, ast.FunctionDef) or docstring,
                                    f"{name}: only methods allowed, found {ast.unparse(item)[:60]}")
                self.assertNotIn("__init__", methods(node))
                self.assertNotIn("super(", ast.unparse(node))


class ImportsResolve(unittest.TestCase):
    def test_every_global_a_method_uses_exists_in_its_module(self):
        cases = [("main.py", "Root")] + [(m + ".py", c) for m, c, _ in mixins()]
        for filename, cls in cases:
            source = read(filename)
            defined = top_level_names(ast.parse(source))
            missing = sorted(n for n in global_names_used(source, filename, cls)
                             if n not in defined and not hasattr(builtins, n))
            with self.subTest(module=filename):
                self.assertFalse(missing, f"{filename}: names used by {cls} but not defined: {missing}")

    def test_no_mixin_imports_main_and_no_cycles(self):
        graph = {}
        for module, _, _ in mixins():
            tree = ast.parse(read(module + ".py"))
            deps = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    deps |= {a.name.split(".")[0] for a in n.names}
                elif isinstance(n, ast.ImportFrom) and n.module:
                    deps.add(n.module.split(".")[0])
            self.assertNotIn("main", deps, f"{module} imports main")
            graph[module] = deps

        def visit(module, path):
            self.assertNotIn(module, path, f"import cycle: {' -> '.join(path + [module])}")
            for dep in graph.get(module, ()):
                visit(dep, path + [module])
        for module in graph:
            visit(module, [])

    def test_v280_module_names_still_in_main(self):
        released = v280_main()
        if released is None:
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        gone = top_level_names(ast.parse(released)) - top_level_names(ast.parse(read("main.py")))
        # WP3 removed main.py's unused `import shutil` (its only user moved to
        # vdl_android, which imports shutil itself; reported in the WP3 section
        # of docs/V2.9-TEST-REPORT.md). Everything else must still be there.
        self.assertEqual(sorted(gone), ["shutil"], "no longer available as main.<name>")


def _without_plan_title(node):
    """v3.0 Phase 2 (the Plan): TITLES gains exactly one entry, "plan": "Plan" (the
    screen title); without it TITLES must be v2.8.0's."""
    if node.targets[0].id != "TITLES" or not isinstance(node.value, ast.Dict):
        return node
    added = {("plan", "Plan"), ("live", "Live TV")}          # v3.0 Phase 2, v3.1 (Live TV)
    pairs = [(k, v) for k, v in zip(node.value.keys, node.value.values)
             if not (isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                     and (k.value, v.value) in added)]
    node.value.keys, node.value.values = [k for k, _ in pairs], [v for _, v in pairs]
    return node


class ConstantsUnchanged(unittest.TestCase):
    def test_module_constants_are_v280s_wherever_they_live(self):
        # WP4 moves a few constants (e.g. SUB_MODE_KEYS) to the mixin module that
        # uses them; main.py imports them back. Each must still be v2.8.0's.
        released = v280_main()
        if released is None:
            self.skipTest("git or tag v2.8.0 not available (shallow CI checkout)")
        homes = ["main"] + [m for m, _, _ in mixins()] + ["vdl_android"]
        defined = {}
        for module in homes:
            for n in ast.parse(read(module + ".py")).body:
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    n = _without_plan_title(untranslate(n))
                    defined.setdefault(n.targets[0].id, []).append((module, ast.dump(n)))
        for n in ast.parse(released).body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                name = n.targets[0].id
                with self.subTest(constant=name):
                    self.assertEqual(len(defined.get(name, [])), 1, f"{name} defined in {defined.get(name)}")
                    self.assertEqual(defined[name][0][1], ast.dump(n), f"{name} changed")


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
                     "needs a display (Kivy window)")
class RealClass(unittest.TestCase):
    def test_root_resolves_every_v280_method(self):
        sys.path.insert(0, ROOT)
        import main
        names = all_root_methods()
        for name in names:
            with self.subTest(method=name):
                self.assertTrue(callable(getattr(main.Root, name)) or isinstance(
                    getattr(main.Root, name), property))
        for module, cls, _ in mixins():
            mixin = getattr(sys.modules[module], cls)
            self.assertIn(mixin, main.Root.__mro__)
            self.assertLess(main.Root.__mro__.index(mixin),
                            main.Root.__mro__.index(main.BoxLayout), "mixins come before BoxLayout")


if __name__ == "__main__":
    unittest.main()
