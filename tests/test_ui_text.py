"""v2.7.0 audit M5: Library titles in at most two lines, never cut inside a word. Offline
(measured in characters here; the app measures with the real font)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vdl_text import fit_words  # noqa: E402

M = len         # one character = one unit of width


class FitWords(unittest.TestCase):
    def fit(self, text, width=20, lines=2):
        return fit_words(text.split(), width, lines, M)

    def test_short_title_unchanged(self):
        self.assertEqual(self.fit("Me at the zoo"), "Me at the zoo")

    def test_wraps_on_words_and_keeps_the_beginning(self):
        out = self.fit("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)")
        self.assertEqual(out, "Rick Astley - Never\nGonna Give You Up…")
        for line in out.split("\n"):
            self.assertLessEqual(len(line), 20)

    def test_never_more_than_the_allowed_lines(self):
        for text in ("a b c d e f g h i j k l m n o p q r s t u v w x y z " * 3,
                     "Lecture 7: Supercalifragilisticexpialidociousness explained",
                     "Supercalifragilisticexpialidociousness", "x"):
            for lines in (1, 2):
                out = self.fit(text, lines=lines)
                self.assertLessEqual(len(out.split("\n")), lines, (text, out))
                self.assertTrue(all(len(line) <= 20 for line in out.split("\n")), (text, out))

    def test_words_are_not_cut_except_an_over_long_one(self):
        out = self.fit("Lecture 7: Supercalifragilisticexpialidociousness explained")
        self.assertEqual(out.split("\n")[0], "Lecture 7:")
        self.assertTrue(out.split("\n")[1].startswith("Supercalifragilisti"))
        self.assertTrue(out.endswith("…"))
        words = set("Hotuba ya Rais kuhusu elimu na teknolojia kwa vijana".split())
        out = self.fit("Hotuba ya Rais kuhusu elimu na teknolojia kwa vijana")
        for part in out.replace("…", "").split():
            self.assertIn(part, words)

    def test_one_line(self):
        self.assertEqual(self.fit("Big Buck Bunny 60fps 4K - Official", lines=1), "Big Buck Bunny\u2026")
        self.assertEqual(self.fit("Big Buck Bunny 60fp", lines=1), "Big Buck Bunny 60fp")


if __name__ == "__main__":
    unittest.main()
