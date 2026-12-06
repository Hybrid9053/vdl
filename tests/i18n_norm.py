"""
v2.9.0 WP5: undo tr() wrapping in a syntax tree, so code can still be compared
statement for statement with v2.8.0 (tests/test_root_split.py).

    tr("Library")                         ->  "Library"
    tr("{n} queued", n=queued)            ->  f"{queued} queued"
    tr("{size}/s", size=human(x))         ->  f"{human(x)}/s"
    tr("{p:>3}%", p=pct)                  ->  f"{pct:>3}%"

Only a call to the name `tr` with exactly one plain string literal and named
keywords is undone, and only into exactly the f-string it stands for. Anything
else stays a call and so still differs from v2.8.0: a changed text, a
different placeholder, a computed argument, a missing keyword.
"""

import ast
import copy
import string


def _joined(template, values):
    parts, text, used = [], "", set()
    for literal, field, spec, conversion in string.Formatter().parse(template):
        text += literal
        if field is None:
            continue
        if field not in values or "{" in (spec or ""):
            return None                      # not something tr() could stand for
        used.add(field)
        if text:
            parts.append(ast.Constant(text))
            text = ""
        parts.append(ast.FormattedValue(
            value=copy.deepcopy(values[field]),
            conversion=ord(conversion) if conversion else -1,
            format_spec=ast.JoinedStr([ast.Constant(spec)]) if spec else None))
    if text:
        parts.append(ast.Constant(text))
    if used != set(values):
        return None                          # a keyword the text never uses
    return ast.JoinedStr(parts)


class _Untranslate(ast.NodeTransformer):
    def visit_Call(self, node):
        self.generic_visit(node)
        if not (isinstance(node.func, ast.Name) and node.func.id == "tr" and len(node.args) == 1
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
                and all(k.arg for k in node.keywords)):
            return node
        if not node.keywords:
            return ast.copy_location(ast.Constant(node.args[0].value), node)
        try:
            joined = _joined(node.args[0].value, {k.arg: k.value for k in node.keywords})
        except ValueError:                   # not a valid format string
            return node
        if joined is None:
            return node
        return ast.copy_location(joined, node)


def untranslate(tree):
    """A copy of tree with every tr(...) call replaced by the literal or f-string it wraps."""
    return ast.fix_missing_locations(_Untranslate().visit(copy.deepcopy(tree)))
