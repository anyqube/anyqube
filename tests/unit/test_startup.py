# SPDX-License-Identifier: GPL-2.0-or-later
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import guid  # noqa: E402
import lockdown  # noqa: E402
import qemu  # noqa: E402
import startup  # noqa: E402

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


class Startup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.socket = pathlib.Path(folder.name, "work/qrexec.work")
        self.socket.parent.mkdir()
        self.now = 1000
        for target, name, value in ((lockdown, "QREXEC", folder.name),
                                    (startup.time, "monotonic", lambda: self.now)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start = startup.Startup("work")

    def after(self, seconds, line=True, paused=False, stopping=False):
        self.now += seconds
        return self.start.news(line, paused, stopping)

    def test_no_answer(self):
        self.after(10000, line=False)
        self.assertIsNone(self.after(1))
        self.assertIsNone(self.after(59))
        self.assertFalse(self.start.failed)
        self.assertEqual(self.after(1), "work does not take commands: its program for them did not "
                         "start within 60 seconds. The qube is being stopped. Start it again.")
        self.assertTrue(self.start.failed)
        self.assertIsNone(self.after(1))

    def test_an_answer_counts_as_ready_and_lasts(self):
        self.socket.touch()  # the line of Fedora was lost
        self.assertIsNone(self.after(5, line=False))
        self.assertEqual(self.start.ready_at, 1005)
        self.socket.unlink()
        self.assertIsNone(self.after(1000))
        self.assertFalse(self.start.failed)

    def test_no_message_while_it_stops_or_is_paused(self):
        self.after(0)
        self.assertIsNone(self.after(1000, paused=True))
        self.assertIsNone(self.after(1000, stopping=True))
        self.assertFalse(self.start.failed)

    def test_still_starting(self):
        self.assertIsNone(self.after(59, line=False))
        self.assertEqual(self.after(1, line=False),
                         "work is still starting, for 1 minute. Ctrl-C stops it")
        self.assertIsNone(self.after(59, line=False))
        self.assertRegex(self.after(1, line=False, stopping=True),
                         "for 2 minutes. A second Ctrl-C kills it at once and can lose files")
        self.assertIsNone(self.after(60, line=False, paused=True))
        self.assertIn("for 100 minutes", self.after(97 * 60, line=False))
        self.assertIsNone(self.start.ready_at)

    def test_the_clock_for_windows_waits(self):
        windows = guid.Windows.__new__(guid.Windows)
        windows.told, windows.connected, windows.folder, windows.limit = False, False, None, None
        windows.display = ":1"
        windows.process = mock.Mock(**{"poll.return_value": None})
        self.now += 10000
        self.assertIsNone(windows.news())
        windows.start_clock()
        self.now += guid.WAIT - 1
        windows.start_clock()  # does not start again
        self.assertIsNone(windows.news())
        self.now += 1
        self.assertIn("within 300 seconds", windows.news())


class Waiting(unittest.TestCase):
    """qemu.py with a pretended QEMU, in real time."""
    def run_fake(self, text, stops, events=(), daemons=None):
        """events: what happens after how many seconds, a signal or a function."""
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
                mock.patch.object(startup, "WAIT", 1), \
                mock.patch.object(lockdown, "QREXEC", folder.name):
            _, resume, wait = qemu.start(spawn, {"memory": 64, "kernel": "", "initrd": ""},
                                         files["root"], 3, log, files)
            resume()
            start, signals = startup.Startup("work"), []

            def happens(event):
                if event == "ready":
                    (pathlib.Path(folder.name, "work")).mkdir()
                    pathlib.Path(folder.name, "work/qrexec.work").touch()
                    return
                signals.append(time.monotonic())
                if event == "Ctrl-C":
                    start.interrupts.append(signals[-1])
            timers = [threading.Timer(seconds, happens, [event]) for seconds, event in events]
            for timer in timers:
                timer.start()
            began = time.monotonic()
            result = wait(daemons, signals, None, None, start)
            self.seconds = time.monotonic() - began
            for timer in timers:
                timer.cancel()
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

    def test_only_a_second_ctrl_c_kills_before_it_is_ready(self):
        said, result = self.run_fake("", False, [
            (0, "SIGHUP"), (1.5, "SIGTERM"), (3, "Ctrl-C"), (3.1, "Ctrl-C"), (5, "Ctrl-C")])
        self.assertEqual(result, "the VM was killed because of a second Ctrl-C")
        self.assertGreater(self.seconds, 4.5)  # so neither the others nor the 2 seconds did it
        self.assertEqual(said, [startup.STOPPING])

    def test_a_helper_that_ends_does_not_kill_before_it_is_ready(self):
        dead = mock.Mock(**{"poll.return_value": 1})
        result = self.run_fake("", False, [(4, "Ctrl-C"), (5.5, "Ctrl-C")], {"passt": dead})[1]
        self.assertIn("second Ctrl-C", result)
        self.assertGreater(self.seconds, 5)

    def test_requests_from_before_do_not_kill_a_ready_qube(self):
        said, result = self.run_fake("", False, [(0, "SIGHUP"), (1.5, "SIGHUP"), (3, "ready")])
        self.assertEqual(said, [startup.STOPPING, "stopping the VM, which can take up to 2 seconds"])
        self.assertIn("did not stop within 2 seconds", result)
        self.assertGreater(self.seconds, 4.9)  # 2 seconds from ready on
        events = [(0, "SIGHUP"), (1.5, "ready"), (2.5, "SIGTERM")]
        self.assertIn("second signal", self.run_fake("", False, events)[1])


if __name__ == "__main__":
    unittest.main()
