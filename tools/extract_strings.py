#!/usr/bin/env python3
"""
v2.9.0 WP5: collect every tr("...") text into locale/en.json.

    python tools/extract_strings.py           write locale/en.json
    python tools/extract_strings.py --check   exit 1 if locale/en.json is out of date

locale/en.json maps each English text to itself. It is the template for a
translation (Swahili in v3.0): copy it to locale/<language>.json and replace
the values. The app does not read it in 2.9 (English needs no catalogue).

Texts are found in the Python code of the files in SCOPE and in the KV rules
of vdl_ui.KV. Files outside SCOPE are English only for now: the engine
(vdl_core.py), the updater (vdl_update.py), the player (vdl_player.py), the
Android glue (vdl_android.py) and the CLI (vdl.py).
"""

import ast
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EN_JSON = os.path.join(ROOT, "locale", "en.json")

SCOPE = ["main.py", "vdl_ui.py", "vdl_dialogs.py", "vdl_ctl_update.py", "vdl_ctl_subtitles.py",
         "vdl_ctl_collect.py", "vdl_ctl_downloads.py", "vdl_ctl_library.py", "vdl_ctl_storage.py",
         "vdl_ctl_plan.py", "vdl_live_ui.py", "vdl_live_player.py"]
# (v3.1) KV rules of other modules whose texts are translated too
EXTRA_KV = ["vdl_live_ui.py"]

KV_RULE = re.compile(r"^(\s*)([a-z_][a-z_0-9]*):\s*(\S.*)$")


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def tr_calls(tree):
    """Every call to the name tr in a syntax tree."""
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "tr"]


def kv_source():
    """The text of vdl_ui.KV, read from the source (vdl_ui imports Kivy)."""
    for node in ast.parse(read("vdl_ui.py")).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "KV"):
            return node.value.value
    raise LookupError("vdl_ui.KV not found")


def kv_source_of(name):
    """The KV string of another module (v3.1), read from the source."""
    for node in ast.parse(read(name)).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "KV"):
            return node.value.value
    raise LookupError(f"{name}: KV not found")


def kv_rules(kv=None):
    """(line number, property, parsed expression) for each one-line KV property rule."""
    out = []
    for number, line in enumerate((kv if kv is not None else kv_source()).splitlines(), 1):
        m = KV_RULE.match(line)
        if not m or m.group(2).startswith("on_") or m.group(2) == "id":
            continue
        try:
            out.append((number, m.group(2), ast.parse(m.group(3).strip(), mode="eval")))
        except SyntaxError:
            continue                        # a canvas instruction or other non-expression line
    return out


def strings():
    """The sorted, unique texts passed to tr() in SCOPE and the KV rules."""
    found = set()
    for name in SCOPE:
        for call in tr_calls(ast.parse(read(name))):
            if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                found.add(call.args[0].value)
    extra = [kv_source_of(name) for name in EXTRA_KV]
    for _number, _prop, expr in kv_rules() + [r for kv in extra for r in kv_rules(kv)]:
        for call in tr_calls(expr):
            if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                found.add(call.args[0].value)
    return sorted(found)


def render():
    return json.dumps({s: s for s in strings()}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main(argv):
    text = render()
    if "--check" in argv:
        try:
            current = open(EN_JSON, encoding="utf-8").read()
        except OSError:
            current = None
        if current != text:
            print("locale/en.json is out of date - run tools/extract_strings.py")
            return 1
        print(f"locale/en.json is up to date ({len(strings())} texts)")
        return 0
    os.makedirs(os.path.dirname(EN_JSON), exist_ok=True)
    with open(EN_JSON, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote locale/en.json ({len(strings())} texts)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
