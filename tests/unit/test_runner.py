# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import pathlib
import signal
import sys
import tempfile
import unittest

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
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name, "x")

        def read(text):
            path.write_text(text, encoding="utf-8")
            return run.read_settings(path)

        self.assertEqual(read(json.dumps(good)), good)
        wrong = ({"cid": 5}, {"name": "x"}, {"version": 2}, {"version": True}, {"version": 1.0},
                 {"memory": "256"}, {"memory": 1}, {"kernel": "vmlinuz"},
                 {"initrd": "/nonexistent"})
        bad = [json.dumps(settings) for settings in
               (*({**good, **change} for change in wrong), [], {"version": 1})]
        for text in [*bad, json.dumps(good)[:-1] + ', "memory": 512}',
                     json.dumps(good) + " " * run.MAX_SETTINGS]:
            with self.subTest(text[:200]), self.assertRaises(run.Refused):
                read(text)
        path.unlink()
        os.mkfifo(path)
        signal.alarm(10)  # opening a pipe must not hang; this ends the test if it does
        for special in path, folder.name, "/dev/null":
            with self.subTest(special), self.assertRaises((run.Refused, IsADirectoryError)):
                run.read_settings(special)
        signal.alarm(0)
