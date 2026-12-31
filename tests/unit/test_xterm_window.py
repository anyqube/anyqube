# SPDX-License-Identifier: GPL-2.0-or-later
"""The test "xterm" must fail if a window has no border, no name or no picture. Here it looks at
invented pictures."""
import pathlib
import sys
import unittest
from unittest import mock

for folder in "runner", "tests/runner":
    sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / folder))
import check_xterm  # noqa: E402

RED, BLUE, GREY = 0xcc0000, 0x3465a4, 0x808080
WHITE, BLACK = check_xterm.WHITE, check_xterm.BLACK


SCROLLBAR = [(x, y) for x in range(5, 13) for y in range(10, 41)]  # 248 pixels, as xterm has it


def window(border=RED, thick=4, background=WHITE, text=BLACK, lines=3, extra=()):
    """A window with 4 lines of 12 letters, with text in the first ones, and a scroll bar. extra are
    more black pixels."""
    width, height = 17 + 12 * 6 + 2, 4 + 4 * 13
    rows = [[border] * width for _ in range(height)]
    for y in range(thick, height - thick):
        for x in range(thick, width - thick):
            letter = x >= 17 and (x - 17) % 6 in (1, 2) and 3 <= (y - 2) % 13 < 11
            rows[y][x] = text if letter and (y - 2) // 13 < lines else background
    for x, y in *SCROLLBAR, *extra:
        rows[y][x] = BLACK
    return rows


def marks(right=83, bottom=41, **options):
    return window(extra=[(x, y) for y in range(4, 52) for x in range(17, 87)
                         if x >= right or y >= bottom], **options)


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
        for x, y in (0, 30), (90, 30), (50, 3), (50, 52):  # one wrong pixel at each side
            rows = window()
            rows[y][x] = BLUE
            self.finds("border", rows)

    def test_the_name(self):
        for title in None, "", "hello", "[b] hello", "[a] other":
            self.finds("name", window(), title)

    def test_the_picture(self):
        cursor = [(x, y) for x in range(17, 23) for y in range(15, 28)]
        self.finds("no text", window(lines=0))  # only the scroll bar
        self.finds("no text", window(lines=0, extra=cursor))
        self.finds("not white", window(background=BLACK))
        rows = window()
        rows[45][50] = GREY  # not drawn yet
        self.finds("808080", rows)

    def test_no_window(self):
        found = " ".join(check_xterm.faults("a", RED, None, []))
        for text in "name", "border", "not white", "no text":
            self.assertIn(text, found)

    def test_a_drawn_window(self):
        self.assertEqual(check_xterm.missing(marks()), [])
        self.assertEqual(check_xterm.missing(marks(right=87)), ["the mark in the last column"])
        self.assertEqual(check_xterm.missing(marks(right=84)), ["the mark in the last column"])
        self.assertEqual(check_xterm.missing(marks(bottom=52)), ["the mark in the last row"])
        self.assertEqual(check_xterm.missing(marks(bottom=42)), ["the mark in the last row"])
        for rows in [], marks()[:-1], [row[:-1] for row in marks()]:
            self.assertIn("size", check_xterm.missing(rows)[0])

    def test_marks_without_text(self):
        self.assertEqual(check_xterm.missing(marks(lines=0)), [
            f"11 letters in line {line}" for line in (1, 2, 3)])
        self.assertEqual(check_xterm.missing(marks(lines=2)), ["11 letters in line 3"])
        rows = marks()
        for y in range(15, 28):
            rows[y][29:35] = [WHITE] * 6
        self.assertEqual(check_xterm.missing(rows), ["1 letters in line 2"])

    def test_a_window_that_closes_has_no_name(self):
        class Gone(Exception):
            pass
        found = mock.Mock()
        found.get_full_property.side_effect = Gone
        self.assertIsNone(check_xterm.name_of(found, 39, Gone))
        for value in "[a] hello", b"[a] hello":
            found.get_full_property.side_effect = [mock.Mock(value=value)]
            self.assertEqual(check_xterm.name_of(found, 39, Gone), "[a] hello")


if __name__ == "__main__":
    unittest.main()
