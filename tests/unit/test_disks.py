# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import disks  # noqa: E402
import qemu  # noqa: E402

FAKE = """
import os, sys, time
control = int(sys.argv[1])
os.write(control, b'{"return": {}}\\n')
time.sleep(0.2)  # the runner reads one answer per command
os.write(control, b'{"return": {}}\\n')
os.write(1, sys.argv[2].encode("latin-1"))
os.write(control, sys.argv[3].encode())
time.sleep(float(sys.argv[4]))
"""
SHUTDOWN = json.dumps({"event": "SHUTDOWN", "data": {"reason": "guest-shutdown"}}) + "\n"


class Disks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        header = bytearray(4096)
        header[1024 + 0x38:1024 + 0x3A] = b"\x53\xEF"
        header[1024 + 0x78:1024 + 0x88] = disks.LABEL
        (self.folder / "private").write_bytes(header)
        for name in "template", "modules", "kernel", "initrd":
            (self.folder / name).write_bytes(b"x")
        self.settings = {name: str(self.folder / name)
                         for name in ("private", "template", "modules", "kernel", "initrd")}
        patch = mock.patch.object(disks, "MIN_FREE", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def open(self, **change):
        files = disks.open_all({**self.settings, **change})
        for file in files.values():
            self.addCleanup(file.close)
        return files

    def test_locks_and_checks(self):
        os.symlink(self.settings["private"], self.folder / "symlink")
        os.link(self.settings["private"], self.folder / "link")
        with self.assertRaisesRegex(ValueError, "in use"):
            self.open(template=self.settings["private"])
        files = self.open()
        self.assertFalse(disks.needs_recovery(files["private"]))
        self.assertEqual([os.fstat(files[name].fileno()).st_nlink for name in disks.SIZES], [0, 0])
        for name in "private", "symlink", "link":
            with self.subTest(name), self.assertRaisesRegex(ValueError, "in use"):
                self.open(private=str(self.folder / name))
        good = pathlib.Path(self.settings["private"]).read_bytes()
        other = self.folder / "other"
        other.write_bytes(good)
        self.open(private=str(other))  # a second qube with the same template
        for name, at, reason in ("label", 1024 + 0x87, "label"), ("magic", 1024 + 0x38, "ext4"):
            bad = self.folder / name
            bad.write_bytes(good[:at] + b"x" + good[at + 1:])
            with self.subTest(name), self.assertRaisesRegex(ValueError, reason):
                self.open(private=str(bad))
        with self.assertRaisesRegex(ValueError, "regular"):
            self.open(private="/dev/null")
        with mock.patch.object(disks, "MIN_FREE", 1 << 60), \
                self.assertRaisesRegex(ValueError, "free"):
            third = self.folder / "third"
            third.write_bytes(good)
            self.open(private=str(third))

    def run_fake(self, console, control, seconds=0.0, signals=()):
        """What the runner says and returns for a QEMU that writes this."""
        started = []

        def spawn(arguments, fds, **options):
            self.arguments = arguments
            started.append(subprocess.Popen(
                [sys.executable, "-c", FAKE, str(fds[0]), console, control, str(seconds)],
                pass_fds=fds, **options))
            return started[0]
        said, files = [], self.open()
        with open(self.folder / "log", "ab") as log, open(os.devnull, "rb") as null, \
                mock.patch.object(qemu, "say", said.append):
            _, resume, wait = qemu.start(spawn, {"memory": 64, **self.settings}, null, 3, log,
                                         files)
            resume()
            result = wait(None, list(signals))
        started[0].kill()
        started[0].wait()
        for file in files.values():
            file.close()
        return said, result

    def test_text_of_the_vm(self):
        note = "ANYQUBE-INIT NOTE "
        text = (f"{note}a\x1b[2J\x9b\r\nx {note}no\n{note}{'b' * 1000}\n" + f"{note}c\n" * 150)
        said, result = self.run_fake(text, SHUTDOWN)
        self.assertEqual(result, 0)
        self.assertEqual(said, ["the VM says: a[2J", "the VM says: " + "b" * 200,
                                *["the VM says: c"] * 98, "the VM says more, which is not shown"])
        self.assertEqual((self.folder / "log").read_bytes(), text.encode("latin-1"))
        self.assertIn("read-only", " ".join(self.arguments))

    def test_failure_text_only_makes_it_worse(self):
        fail = "\nANYQUBE-INIT FAIL first\nANYQUBE-INIT FAIL second"
        said, result = self.run_fake(fail, SHUTDOWN)
        self.assertEqual((said, result), (["the VM says: first"], "the VM reported a failure"))

    def test_half_a_message_does_not_delay_the_kill(self):
        now = time.monotonic()
        with mock.patch.object(qemu, "STOP_SECONDS", 1):
            said, result = self.run_fake("", '{"event', 60, [now])
        self.assertIn("did not stop within 1 seconds and was killed", result)
        self.assertLess(time.monotonic() - now, 20)
        self.assertEqual(len(said), 1)

    def test_only_a_later_second_signal_kills(self):
        with mock.patch.object(qemu, "STOP_SECONDS", 1):
            self.assertIn("did not stop", self.run_fake("", "", 60, [5, 5.5])[1])
        self.assertIn("second signal", self.run_fake("", "", 60, [5, 7])[1])
