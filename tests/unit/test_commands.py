# SPDX-License-Identifier: GPL-2.0-or-later
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import commands  # noqa: E402
import lockdown  # noqa: E402
import qemu  # noqa: E402

READY = "\r\nANYQUBE-INIT READY\r\n"
# A QEMU that writes this text. If STOPS, it ends when the power button is pressed.
FAKE = """
import json, os, sys
control, text, stops = int(sys.argv[1]), sys.argv[2], sys.argv[3] == "True"
os.write(1, text.encode())
for line in os.fdopen(os.dup(control)):
    os.write(control, b'{"return": {}}\\n')
    if stops and json.loads(line)["execute"] == "system_powerdown":
        os.write(control, b'{"event": "SHUTDOWN", "data": {"reason": "guest-shutdown"}}\\n')
        break
"""


class Commands(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        (self.folder / "work").mkdir()
        self.socket = self.folder / "work/qrexec.work"
        self.now = 1000
        for target, name, value in ((lockdown, "QREXEC", folder.name),
                                    (commands.time, "monotonic", lambda: self.now)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.commands = commands.Commands("work")

    def after(self, seconds, ready=True, paused=False):
        self.now += seconds
        return self.commands.news(ready, paused)

    def test_no_answer(self):
        self.assertIsNone(self.after(500, ready=False))  # a long repair
        self.assertIsNone(self.after(0))
        self.assertIsNone(self.after(59))
        self.assertFalse(self.commands.failed)
        self.assertEqual(self.after(1), "work does not take commands: its program for them did not "
                         "start within 60 seconds. The qube is being stopped. Start it again.")
        self.assertTrue(self.commands.failed)
        self.assertIsNone(self.after(1))

    def test_an_answer_in_time(self):
        self.after(0)
        self.after(59)
        self.socket.touch()
        self.assertIsNone(self.after(1000))
        self.assertFalse(self.commands.failed)

    def test_a_pause_does_not_count(self):
        self.after(0)
        self.assertIsNone(self.after(1000, paused=True))
        self.assertIsNone(self.after(59))
        self.assertIn("does not take commands", self.after(1))

    def test_the_line_never_comes(self):
        self.assertIsNone(self.after(599, ready=False))
        self.assertIn("work has not said within 600 seconds that its private disk is ready",
                      self.after(1, ready=False))
        self.assertIsNone(self.after(1000, ready=False))  # it says so once
        self.assertFalse(self.commands.failed)
        self.assertIsNone(self.after(0))  # the line comes late
        self.assertIn("does not take commands", self.after(60))


class Waiting(unittest.TestCase):
    """qemu.py with a pretended QEMU, in real time."""
    def run_fake(self, text, stops):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        started, said = [], []

        def spawn(_arguments, fds, **options):
            started.append(subprocess.Popen(
                [sys.executable, "-c", FAKE, str(fds[0]), text, str(stops)], pass_fds=fds,
                **options))
            return started[0]
        files = {name: open(os.devnull, "rb")
                 for name in ("root", "layer", "swap", "private", "modules", "kernel", "initrd")}
        for file in files.values():
            self.addCleanup(file.close)
        with open(f"{folder.name}/log", "ab") as log, mock.patch.object(qemu, "say", said.append), \
                mock.patch.object(qemu, "STOP_SECONDS", 2), \
                mock.patch.multiple(commands, WAIT=1, READY_WAIT=3), \
                mock.patch.object(lockdown, "QREXEC", folder.name):
            _, resume, wait = qemu.start(spawn, {"memory": 64, "kernel": "", "initrd": ""},
                                         files["root"], 3, log, files)
            resume()
            result = wait(None, [], None, None, commands.Commands("work"))
        started[0].kill()
        started[0].wait()
        return said, result

    def test_stops_cleanly(self):
        said, result = self.run_fake(READY, True)
        self.assertIn("work does not take commands", said[0])
        self.assertIn("stopping the VM", said[1])
        self.assertEqual(result,
                         "the VM was stopped cleanly because it does not take commands")

    def test_hangs_also_while_it_stops(self):
        said, result = self.run_fake(READY, False)
        self.assertIn("work does not take commands", said[0])
        self.assertEqual(result, "the VM did not stop within 2 seconds and was killed. "
                         "It had to stop because it does not take commands")


if __name__ == "__main__":
    unittest.main()
