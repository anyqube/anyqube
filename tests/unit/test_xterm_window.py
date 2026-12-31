# SPDX-License-Identifier: GPL-2.0-or-later
"""The test "xterm" must fail if a window has no border, no name or no picture. Here it looks at
invented pictures."""
import pathlib
import sys
import unittest

for folder in "runner", "tests/runner":
    sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / folder))
import check_xterm  # noqa: E402

RED, BLUE, GREY = 0xcc0000, 0x3465a4, 0x808080
WHITE, BLACK = check_xterm.WHITE, check_xterm.BLACK


def window(border=RED, thick=4, background=WHITE, text=BLACK):
    """A window of 100x60 pixels with three lines of text."""
    rows = [[border] * 100 for _ in range(60)]
    for y in range(thick, 60 - thick):
        for x in range(thick, 100 - thick):
            rows[y][x] = text if y in (20, 30, 40) and 10 <= x < 90 else background
    return rows


class XtermWindow(unittest.TestCase):
    def finds(self, text, rows, title="[a] hello"):
        found = check_xterm.faults("a", RED, title, rows)
        self.assertEqual(len(found), 1, found)
        self.assertIn(text, found[0])

    def test_a_good_window_has_no_fault(self):
        self.assertEqual(check_xterm.faults("a", RED, "[a] hello", window()), [])

    def test_the_border(self):
        self.finds("border", window(border=WHITE))  # none
        self.finds("border", window(border=BLUE))  # of the other qube
        self.finds("border", window(thick=3))
        for x, y in (0, 30), (99, 30), (50, 3), (50, 56):  # one wrong pixel at each side
            rows = window()
            rows[y][x] = BLUE
            self.finds("border", rows)

    def test_the_name(self):
        for title in None, "", "hello", "[b] hello", "[a] other":
            self.finds("name", window(), title)

    def test_the_picture(self):
        self.finds("no text", window(text=WHITE))  # empty
        self.finds("not white", window(background=BLACK))
        rows = window()
        rows[50][50] = GREY  # not drawn yet
        self.finds("808080", rows)

    def test_no_window(self):
        found = " ".join(check_xterm.faults("a", RED, None, []))
        for text in "name", "border", "not white", "no text":
            self.assertIn(text, found)

    def test_the_marks(self):
        def marks(right=92, bottom=45):
            rows = window()
            for y in range(4, 56):
                for x in range(4, 96):
                    if x >= right or y >= bottom:
                        rows[y][x] = BLACK
            return rows
        self.assertTrue(check_xterm.marked(marks()))
        for rows in [], window(), marks(right=96), marks(bottom=56), marks(right=93):
            self.assertFalse(check_xterm.marked(rows))


if __name__ == "__main__":
    unittest.main()
