# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import disks  # noqa: E402
import qemu  # noqa: E402

WAIT = disks.WAIT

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
# Its disk is full. It pauses again until the runner has let it continue NEEDED times. The
# argument state is "STATE NEEDED". First the private disk is full, from the third time the layer.
FULL = """
import json, os, sys, time
control, log, state, shutdown = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
state, needed = state.split()
def send(message):
    os.write(control, json.dumps(message).encode() + b"\\n")
tries = -1
for line in os.fdopen(os.dup(control)):
    command = json.loads(line)["execute"]
    with open(log, "a") as file:
        print(command, file=file)
    tries += command == "cont"
    send({"return": {"status": state} if command == "query-status" else {}})
    if command == "cont" and tries < int(needed):
        send({"event": "BLOCK_IO_ERROR", "data": {
            "node-name": "private" if tries < 2 else "layer"}})
        send({"event": "STOP"})
    elif command == "cont":
        time.sleep(1)  # so long that the runner notices that it runs
        send(json.loads(shutdown))
        break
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
        for name, value in ("MIN_FREE", 0), ("WAIT", 0):
            patch = mock.patch.object(disks, name, value)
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

    def test_waits_for_the_qemu_of_a_killed_runner(self):
        """It can have the disk for longer than the lock on the name."""
        code = ("import fcntl, sys, time; file = open(sys.argv[1]); fcntl.flock(file, 2)\n"
                "print(flush=True); time.sleep(1)")
        self.assertGreater(WAIT, 1)  # the real one; 0.4 seconds were seen on a fast computer
        for wait, works in (10, True), (0.3, False):
            with self.subTest(wait), mock.patch.object(disks, "WAIT", wait), subprocess.Popen(
                    [sys.executable, "-c", code, self.settings["private"]],
                    stdout=subprocess.PIPE) as old:
                old.stdout.readline()
                began = time.monotonic()
                if works:
                    for file in self.open().values():
                        file.close()
                else:
                    with self.assertRaisesRegex(ValueError, "already in use"):
                        self.open()
                self.assertLess(time.monotonic() - began, 5)

    def run_fake(self, console, control, seconds=0.0, signals=None, program=FAKE):
        """What the runner says and returns for a QEMU that writes this."""
        started = []

        def spawn(arguments, fds, **options):
            self.arguments = arguments
            started.append(subprocess.Popen(
                [sys.executable, "-c", program, str(fds[0]), console, control, str(seconds)],
                pass_fds=fds, **options))
            return started[0]
        said, files = [], self.open()
        with open(self.folder / "log", "ab") as log, open(os.devnull, "rb") as null, \
                mock.patch.object(qemu, "say", said.append):
            _, resume, wait = qemu.start(spawn, {"memory": 64, **self.settings}, null, 3, log,
                                         files)
            resume()
            result = wait(None, [] if signals is None else signals)
        started[0].kill()
        started[0].wait()
        for file in files.values():
            file.close()
        return said, result

    def test_text_of_the_vm(self):
        note = "ANYQUBE-INIT NOTE "
        text = (f"{note}a\x1b[2J\x9b\r\nx {note}no\n{note}{'b' * 1000}\n" + f"{note}c\n" * 450)
        said, result = self.run_fake(text, SHUTDOWN)
        self.assertEqual(result, 0)
        self.assertEqual(said, ["the VM | a[2J", "the VM | " + "b" * 200,
                                *["the VM | c"] * 397, "the VM | more, which is not shown"])
        self.assertEqual((self.folder / "log").read_bytes(), text.encode("latin-1"))
        self.assertIn("read-only", " ".join(self.arguments))

    def test_failure_text_only_makes_it_worse(self):
        fail = "\nANYQUBE-INIT FAIL first\nANYQUBE-INIT FAIL second"
        said, result = self.run_fake(fail, SHUTDOWN)
        self.assertEqual((said, result), (["the VM | first"], "the VM reported a failure"))

    def test_killed_from_outside(self):
        killed = FAKE + "os.kill(os.getpid(), 9)\n"
        self.assertIn("ran out of memory", self.run_fake("", "", program=killed)[1])
        self.assertIn("QubesDB was stopped", self.run_fake("", "")[1])
        self.assertEqual(self.run_fake("", SHUTDOWN, program=killed)[1], 0)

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

    def run_full(self, state, retry=0.1, program=FULL, **options):
        log = self.folder / "commands"
        log.unlink(missing_ok=True)
        with mock.patch.multiple(qemu, STOP_SECONDS=3, RETRY_SECONDS=retry):
            said, result = self.run_fake(str(log), state, SHUTDOWN, program=program, **options)
        return said, result, log.read_text(encoding="utf-8").split().count("cont")

    def test_full_disk(self):
        self.addCleanup(signal.alarm, 0)
        signal.alarm(60)  # without a retry the VM would stay paused for ever
        paused, other = (f"the disk with {place} is full. The qube is paused until there is space"
                         for place in (self.settings["private"], disks.TEMPORARY))
        again = "there is space again. The qube continues"
        warning = "the qube cannot stop cleanly before there is space"
        self.assertEqual(self.run_full("io-error 3"), ([paused, other, again], 0, 4))
        self.assertEqual(" ".join(self.arguments).count("werror=enospc"), 5)
        said, result, tries = self.run_full("io-error 3", 60, signals=[1])
        self.assertEqual((sorted(said)[1:], tries), ([paused, warning], 1))
        self.assertIn("did not stop within 3 seconds and was killed", result)
        # Space came back just before the stop. The runner must not wait for its next try, not say
        # that the qube cannot stop, and still say that the qube went on.
        signals = []
        later = threading.Timer(1, signals.append, [1])
        later.start()
        said, result, tries = self.run_full("io-error 1", 60, signals=signals)
        self.assertEqual((said[0], said[2:], result, tries), (paused, [again], 0, 2))
        # Another reason for a pause: the runner must not let the VM go on.
        said, result, tries = self.run_full("internal-error 3", signals=[1])
        self.assertEqual((len(said), tries), (1, 1))
        self.assertIn("was killed", result)

    def test_names_each_disk_that_is_full(self):
        for name, place in (("private", self.settings["private"]), ("layer", disks.TEMPORARY),
                            ("swap", disks.TEMPORARY), ("other", "a file of the qube")):
            with self.subTest(name):
                said = self.run_full("io-error 1", program=FULL.replace('"private"', f'"{name}"'))[0]
                self.assertIn(f"the disk with {place} is full. ", said[0])

    def test_warns_only_once_that_it_cannot_stop_cleanly(self):
        said, result, tries = self.run_full("io-error 1000", signals=[1])
        self.assertIn("was killed", result)
        self.assertGreater(tries, 3)  # each of them could repeat the warning
        self.assertEqual(said.count("the qube cannot stop cleanly before there is space"), 1)
