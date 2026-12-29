# SPDX-License-Identifier: GPL-2.0-or-later
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import run  # noqa: E402


class Runner(unittest.TestCase):
    def test_names(self):
        for name in "a", "Work-1", "x.y_z", "row", "ro.x", "a" * 31:
            self.assertEqual(run.check_name(name), name)
        for name in ("", "1a", ".x", "-x", "a b", "a/b", "a\n", "é", "a" * 32,
                     "ro", "x.ro"):  # the last two would delete sockets of others
            with self.subTest(name), self.assertRaises(run.Refused):
                run.check_name(name)

    def test_settings(self):
        good = {"version": 1, "memory": 256, "kernel": __file__, "initrd": __file__}

        def read(settings):
            with mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(settings))):
                return run.read_settings("x")

        self.assertEqual(read(good), good)
        wrong = ({"cid": 5}, {"name": "x"}, {"version": 2}, {"memory": "256"}, {"memory": 1},
                 {"kernel": "vmlinuz"}, {"initrd": "/nonexistent"})
        for bad in [*({**good, **change} for change in wrong), [], {"version": 1}]:
            with self.subTest(bad), self.assertRaises(run.Refused):
                read(bad)
