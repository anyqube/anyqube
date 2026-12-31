# SPDX-License-Identifier: GPL-2.0-or-later
import contextlib
import io
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "runner"))
import reports  # noqa: E402

GOOD = "ANYQUBE-SETTINGS a a Area/City +0100 active active inactive"
ID = "01234567-89ab-cdef-0123-456789abcdef"


class Reports(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = pathlib.Path(folder.name, "log")

    def test_waits_for_a_complete_line(self):
        # What the login service writes, before, in and after the line, and a line cut off.
        broken = "".join(f"{line}\r\n" for line in (
            "\x1b[!p" + GOOD, GOOD[:30] + "\x1b[6n" + GOOD[30:], GOOD + "\x1b[0J", GOOD[:40]))
        self.log.write_text(broken, encoding="utf-8")
        self.assertFalse(reports.has_line(self.log, GOOD, 0.3))

        def write():
            with open(self.log, "a", encoding="utf-8") as file:
                file.write(f"\r\n{GOOD}\r\n")
        later = threading.Timer(0.5, write)
        later.start()
        self.addCleanup(later.join)
        self.assertTrue(reports.has_line(self.log, GOOD))

    def test_wrong_setting_fails(self):
        for right, wrong in (("a a", "a b"), ("Area/City", "Etc/UTC"), ("+0100", "+0000"),
                             ("active active", "active failed"), (" inactive", " active")):
            self.log.write_text(f"\n{GOOD.replace(right, wrong)}\n" * 3, encoding="utf-8")
            with self.subTest(wrong):
                self.assertFalse(reports.has_line(self.log, GOOD, 0.1))

    def test_cut_work_is_no_report(self):
        for text, found in ((f"{ID} {ID[:20]}\n", False), (f"{ID[:20]}\n", False),
                            (f"noth {ID}\n", False), (f"nothing {ID}\n", True),
                            (f"{ID} {ID}\r\n", True)):
            self.log.write_text(f"\nANYQUBE-WORK {text}", encoding="utf-8")
            with self.subTest(text):
                self.assertEqual(bool(reports.work(self.log)), found)

    def test_a_test_that_breaks_goes_through_check(self):
        """check() keeps the logs. A command that never returns ends as an error of Python."""
        def hangs():
            subprocess.run(["sleep", "60"], timeout=0.1, check=False)
        found, output = [], io.StringIO()
        with contextlib.redirect_stderr(output):
            reports.run(hangs, lambda what, ok: found.append((what, ok)))
        self.assertEqual([ok for _, ok in found], [False])
        self.assertIn("TimeoutExpired", found[0][0])
        self.assertIn("in hangs", output.getvalue())  # and says where
        reports.run(lambda: None, lambda *_: self.fail("a good test is no error"))
        self.assertRaises(SystemExit, reports.run, sys.exit, None)  # what check() itself does
        source = pathlib.Path(reports.__file__).with_name("check_disks.py").read_text("utf-8")
        self.assertIn("\nreports.run(tests[sys.argv[1]], check)\n", source)
