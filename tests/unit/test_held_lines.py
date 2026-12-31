# SPDX-License-Identifier: GPL-2.0-or-later
"""Which lines of QubesDB and qrexec the owner sees, and when."""
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import held_lines  # noqa: E402
import qemu  # noqa: E402
import run  # noqa: E402

START = "2026-12-31 23:59:59.123 qrexec-daemon[64]: qrexec-daemon.c:1781:main: "
QREXEC = START + "qrexec-agent has disconnected"
STOP = ["vchan closed", "reconnecting", "terminating"]


class HeldLines(unittest.TestCase):
    def setUp(self):
        self.said = []
        patch = mock.patch.object(qemu, "say", lambda text, output=2: self.said.append(text))
        patch.start()
        self.addCleanup(patch.stop)

    def lines(self, known, *writes):
        """What reads these lines, after it has read them."""
        lines = held_lines.HeldLines(known)
        for text in writes:
            os.write(lines.end, text.encode())
            while lines.read():
                pass
        return lines

    def test_known_lines_wait_for_the_end(self):
        for known, texts in (held_lines.QUBESDB, STOP), (held_lines.QREXEC, [QREXEC]):
            for failed in False, True:
                with self.subTest(texts, failed=failed):
                    self.said.clear()
                    lines = self.lines(known, "\n".join(texts) + "\n")
                    self.assertEqual(self.said, [])
                    lines.finish(failed)
                    self.assertEqual(self.said, texts if failed else [])

    def test_all_other_lines_at_once(self):
        for known, texts in (
                (held_lines.QUBESDB, [
                    "vchan data processing failed, reconnecting", "vchan closed ", " terminating",
                    "x vchan closed", "vchan closed\r", "FATAL: vchan data processing failed", "",
                    QREXEC, "b\xe4d"]),
                (held_lines.QREXEC, [
                    "vchan closed", "qrexec-agent has disconnected", QREXEC + " x", "x " + QREXEC,
                    START + "Failed to reconnect to qrexec-agent, terminating",
                    START + "qrexec-agent has reconnected",
                    "qrexec-policy: refused qrexec-agent_has_disconnected from a to dom0: no rule"])):
            for text in texts:
                with self.subTest(text):
                    self.said.clear()
                    lines = self.lines(known, text + "\n")
                    self.assertEqual(self.said, [text])
                    lines.finish(False)
                    self.assertEqual(self.said, [text])

    def test_parts_of_lines(self):
        lines = self.lines(held_lines.QUBESDB, "vchan ", "closed\nother", " line\nno end")
        self.assertEqual(self.said, ["other line"])
        lines.finish(True)
        self.assertEqual(self.said, ["other line", "no end", "vchan closed"])
        self.said.clear()
        self.lines(held_lines.QUBESDB, "x" * 10000).finish(False)  # it must not grow for ever
        self.assertEqual("".join(self.said), "x" * 10000)
        self.assertGreater(len(self.said), 1)

    def test_too_many_are_shown(self):
        lines = self.lines(held_lines.QUBESDB, "vchan closed\n" * held_lines.MAX_HELD)
        self.assertEqual(self.said, [])
        os.write(lines.end, b"reconnecting\nvchan closed\n")
        lines.read()
        lines.finish(False)
        self.assertEqual(self.said, ["vchan closed"] * held_lines.MAX_HELD +
                         ["reconnecting", "vchan closed"])

    def run_qube(self, result=0, dirty=False, start=lambda errors: None):
        """The real run() with pretended programs. result: how the VM ends, or an error."""
        state, spawn = tempfile.TemporaryDirectory(), mock.Mock()
        self.addCleanup(state.cleanup)
        self.addCleanup(signal.signal, signal.SIGIO, signal.SIG_DFL)
        spawn.return_value.wait.return_value = 0
        for number in run.STOP_SIGNALS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))

        def qubesdb(*arguments):
            os.write(arguments[-1], b"early\nvchan closed\n")
            start(arguments[-1])
            return mock.Mock()

        def qrexec(*arguments):
            os.write(arguments[-1], f"{QREXEC}\n".encode())
            return mock.Mock()

        def wait(*_):
            if isinstance(result, Exception):
                raise result
            return result
        self.said.clear()
        with mock.patch.multiple(
                run, find_qubesdb=mock.Mock(), take_lock=mock.Mock(), STATE=state.name,
                host_zone=lambda: "Etc/UTC", spawner=lambda *_: spawn, lockdown=mock.Mock(),
                claim_cid=lambda: (None, 3), start_qubesdb=qubesdb, start_qrexec=qrexec), \
                mock.patch.object(run.shutil, "which", return_value="/x"), \
                mock.patch.object(run.disks, "open_all", return_value={"private": None}), \
                mock.patch.object(run.disks, "needs_recovery", side_effect=[False, dirty]), \
                mock.patch.object(qemu, "start", return_value=(None, mock.Mock(), wait)):
            return run.run("work", {"private": "/x"}, None)

    def test_only_an_error_shows_them(self):
        running, held = "work is running with CID 3", ["vchan closed", QREXEC]
        self.assertEqual(self.run_qube(), 0)
        self.assertEqual(self.said, ["early", running])
        self.assertEqual(self.run_qube("the VM crashed"), "the VM crashed")
        self.assertEqual(self.said, ["early", running, *held])
        self.assertEqual(self.run_qube(dirty=True), 0)
        self.assertEqual(self.said, [
            "early", running, "the private disk was not stopped cleanly", *held])
        with self.assertRaises(OSError):
            self.run_qube(OSError("x"))
        self.assertEqual(self.said, ["early", running, *held])

        def refuse(_errors):
            raise run.Refused("QubesDB did not start")
        with self.assertRaises(run.Refused):
            self.run_qube(start=refuse)
        self.assertEqual(self.said, ["early", "vchan closed"])

    def test_at_once_while_the_programs_start(self):
        """The runner waits for a program then, and does not look at the pipe itself."""
        seen = []

        def start(errors):
            with subprocess.Popen(["sh", "-c", "sleep 0.3; echo late >&2; sleep 1"], stderr=errors) as child:
                began = time.monotonic()
                with mock.patch.object(qemu, "say", lambda *_: seen.append(time.monotonic() - began)):
                    child.wait(5)
        self.assertEqual(self.run_qube(start=start), 0)
        self.assertEqual(len(seen), 1)
        self.assertLess(seen[0], 1)
        self.assertEqual(signal.getsignal(signal.SIGIO), signal.SIG_IGN)


if __name__ == "__main__":
    unittest.main()
