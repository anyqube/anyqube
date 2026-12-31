# SPDX-License-Identifier: GPL-2.0-or-later
"""How the test "anyqube" looks for the window of a qube."""
import pathlib
import sys
import unittest
from unittest import mock

for folder in "runner", "tests/runner":
    sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / folder))
import check_anyqube  # noqa: E402


class Gone(Exception):
    """As BadWindow of the X server."""


def window(name, **options):
    return mock.Mock(**{"get_full_property.return_value": mock.Mock(value=name), **options})


class Edge(unittest.TestCase):
    def edge(self, *windows, picture=lambda _: b"\x00\x00\xcc\x00"):
        return check_anyqube.edge(windows, "[one] hello", 39, picture, (Gone,))

    def test_finds_its_window(self):
        for name in "[one] hello", b"[one] hello":
            self.assertEqual(self.edge(window("[two] hello"), window(name)), 0xcc0000)
        self.assertIsNone(self.edge(window("[one] user@one:~")))
        self.assertIsNone(self.edge())

    def test_a_window_that_vanishes_is_none(self):
        dead = window("", **{"get_full_property.side_effect": Gone})
        self.assertIsNone(self.edge(dead))
        self.assertEqual(self.edge(dead, window("[one] hello")), 0xcc0000)

        def picture(_):  # it had its name, and then it was closed
            raise Gone
        self.assertIsNone(self.edge(window("[one] hello"), picture=picture))


if __name__ == "__main__":
    unittest.main()
