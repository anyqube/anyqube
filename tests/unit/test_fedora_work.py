# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs the program of the Fedora test here, with a pretended console and fake commands."""
import os
import pathlib
import pty
import re
import select
import signal
import subprocess
import tempfile
import termios
import time
import tty
import unittest

TESTS = pathlib.Path(__file__).parents[1] / "runner"
WORK = TESTS / "fedora-files/etc/anyqube-work.sh"
# What the Fedora test waits for, from its own source.
REPORT = re.search(r'r"(\^ANYQUBE-WORK .*?)"', (TESTS / "check_disks.py").read_text("utf-8"))[1]


class FedoraWork(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.file, self.console = self.folder / "work", self.folder / "console"
        commands = self.folder / "bin"
        commands.mkdir()
        # The real ones would ask or change this computer.
        for name in "systemctl", "qubesdb-read", "modprobe", "touch":
            (commands / name).write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
            (commands / name).chmod(0o755)

    def terminal(self):
        """Makes a terminal the console. Returns both its ends."""
        ends = pty.openpty()
        tty.setraw(ends[1])
        new = self.folder / "new"
        new.symlink_to(os.ttyname(ends[1]))
        new.replace(self.console)
        return ends

    def start(self):
        script = WORK.read_text(encoding="utf-8")
        for real, ours in (("/dev/ttyS0", self.console), ("/home/user/anyqube-work", self.file)):
            self.assertIn(real, script)
            script = script.replace(real, str(ours))
        self.errors = self.folder / "errors"
        with open(self.errors, "wb") as errors:
            work = subprocess.Popen(
                ["bash", "-c", script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=errors, start_new_session=True,
                env={**os.environ, "LC_ALL": "C",
                     "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}"})
        self.addCleanup(work.wait)
        self.addCleanup(os.killpg, work.pid, signal.SIGKILL)
        return work

    def read(self, terminal, until, seconds=10):
        """What arrives at the terminal, up to this pattern or the time limit."""
        said, end = "", time.monotonic() + seconds
        while not re.search(until, said, re.MULTILINE) and time.monotonic() < end:
            if select.select([terminal], [], [], 0.1)[0]:
                said += os.read(terminal, 4096).decode()
        return said

    def test_goes_on_after_a_failed_write(self):
        first, held = self.terminal()
        name = os.ttyname(held)
        termios.tcflow(held, termios.TCOOFF)  # a write now waits
        work = self.start()
        end = time.monotonic() + 10
        while os.readlink(f"/proc/{work.pid}/fd/1") != name:
            self.assertLess(time.monotonic(), end, "the program never opened the console")
            time.sleep(0.01)
        second, other = self.terminal()
        os.close(first)  # cuts the program off, as the login service does
        os.close(held)
        said = self.read(second, REPORT)
        self.assertIn("write error: Input/output error", self.errors.read_text("utf-8"))
        found = re.search(REPORT, said, re.MULTILINE)
        self.assertTrue(found, f"no report after the failed write: {said!r}")
        self.assertEqual(found.groups(), ("nothing", self.file.read_text("utf-8").strip()))
        os.close(second)
        os.close(other)

    def test_failed_work_is_no_report(self):
        self.file.mkdir()  # so it can neither be read nor written
        ours, other = self.terminal()
        self.start()
        said = self.read(ours, r"(?s)(ANYQUBE-WORK.*){2}")
        self.assertIn("ANYQUBE-WORK nothing", said)
        self.assertNotRegex(said, re.compile(REPORT, re.MULTILINE))
        os.close(ours)
        os.close(other)


if __name__ == "__main__":
    unittest.main()
