"""
CI's syntax check (.github/workflows/tests.yml, "Check syntax") must name every
Python file of the app and its tools. Audit finding L6 (Phase 3): vdl_plan.py and
vdl_ctl_plan.py, added in Phase 2, were missing from the list.
"""

import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def compiled_files():
    with open(os.path.join(ROOT, ".github", "workflows", "tests.yml"), encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"run:\s*python -m py_compile (.+)", text)
    if m is None:
        raise AssertionError("tests.yml has no 'python -m py_compile' step")
    return m.group(1).split()


def python_files():
    found = glob.glob(os.path.join(ROOT, "*.py")) + glob.glob(os.path.join(ROOT, "tools", "*.py"))
    return sorted(os.path.relpath(p, ROOT).replace(os.sep, "/") for p in found)


class CiSyntaxCheck(unittest.TestCase):
    def test_every_app_and_tool_file_is_checked(self):
        listed = set(compiled_files())
        missing = [f for f in python_files() if f not in listed]
        self.assertEqual(missing, [], "add these to the py_compile step in tests.yml")

    def test_the_plan_modules_are_checked(self):                    # L6
        listed = compiled_files()
        self.assertIn("vdl_plan.py", listed)
        self.assertIn("vdl_ctl_plan.py", listed)

    def test_every_listed_file_exists_once(self):
        listed = compiled_files()
        self.assertEqual(len(listed), len(set(listed)), "a file is listed twice")
        for rel in listed:
            with self.subTest(file=rel):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, rel)), f"{rel} is listed but missing")


if __name__ == "__main__":
    unittest.main()
