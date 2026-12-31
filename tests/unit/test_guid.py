# SPDX-License-Identifier: GPL-2.0-or-later
"""How the runner treats qubes-guid. The real one runs in tests/runner/check_guid.py."""
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import guid  # noqa: E402
import lockdown  # noqa: E402
import run  # noqa: E402
import window_memory  # noqa: E402


def entry(family, number, cookie=b"secret"):
    return struct.pack(">H", family) + b"".join(
        struct.pack(">H", len(field)) + field for field in (b"host", number, b"KIND", cookie))


class Guid(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = pathlib.Path(folder.name, "cookies")

    def test_only_cookies_of_this_screen_are_taken(self):
        good = [entry(guid.LOCAL, b"1"), entry(guid.ANY, b"1"), entry(guid.LOCAL, b"")]
        self.file.write_bytes(b"".join([
            good[0], entry(guid.LOCAL, b"11"), entry(0, b"1"), good[1], entry(guid.ANY, b"0"),
            good[2], entry(guid.LOCAL, b"1")[:-1]]))  # the last one is cut off
        self.assertEqual(guid.cookies(self.file, b"1"), b"".join(good))
        for text in b"", b"\1", b"\1\0\xff\xff", b"\1\0" + bytes(7):
            self.file.write_bytes(text)
            self.assertEqual(guid.cookies(self.file, b"1"), b"")
        self.file.write_bytes(bytes(guid.MAX_COOKIES + 1))
        self.assertRaisesRegex(ValueError, "larger", guid.cookies, self.file, b"1")
        self.file.unlink()
        os.mkfifo(self.file)
        self.assertRaisesRegex(ValueError, "not a regular", guid.cookies, self.file, b"1")

    def test_why_there_are_no_windows(self):
        self.file.write_bytes(entry(guid.LOCAL, b"1"))
        with mock.patch.dict(os.environ, {"XAUTHORITY": str(self.file)}), \
                mock.patch("shutil.which", return_value="/x/qubes-guid") as which:
            for display in "", "1", "host:1", ":1 ", ":x", "unix:1":
                os.environ["DISPLAY"] = display
                with self.subTest(display), self.assertRaisesRegex(ValueError, "DISPLAY"):
                    guid.find()
            for display in ":1", ":1.0":
                os.environ["DISPLAY"] = display
                self.assertEqual(guid.find(),
                                 ("/x/qubes-guid", display, entry(guid.LOCAL, b"1")))
            os.environ["DISPLAY"] = ":2"
            self.assertRaisesRegex(ValueError, "no cookie", guid.find)
            with mock.patch.dict(os.environ):
                del os.environ["XAUTHORITY"]
                self.assertRaisesRegex(ValueError, "XAUTHORITY is not set", guid.find)
            which.return_value = None
            self.assertRaisesRegex(ValueError, "not in PATH", guid.find)

    def test_advice_names_the_commands_that_the_user_knows(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("ANYQUBE_COMMAND", None)
            self.assertIn("runner/command.py --terminal a", guid.advice("a", {}))
            os.environ["ANYQUBE_COMMAND"] = "anyqube"
            text = guid.advice("a", {})
        self.assertIn("windows: anyqube start --no-windows a.", text)
        self.assertIn("terminal, anyqube terminal a ", text)
        self.assertNotIn("runner/", text)

    def windows(self):
        """A program in place of qubes-guid. Returns it and what spawn got."""
        process = subprocess.Popen(["sleep", "60"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        spawn = mock.Mock(side_effect=[subprocess.Popen(["true"]), process])
        with window_memory.create(64, os.getgid()) as memory:
            found = guid.Windows(spawn, ("qubes-guid", ":1", b"c"), "a", "blue", 5, memory, None)
        return found, spawn.call_args

    def test_ready_is_said_once(self):
        windows, _ = self.windows()
        self.assertFalse(windows.ready(True))
        windows.connected = True
        self.assertEqual([windows.ready(said) for said in (False, None, True, True)],
                         [False, False, True, False])
        windows.close()

    def test_a_dead_window_program_is_never_ready(self):
        windows, _ = self.windows()
        windows.connected = True
        windows.process.kill()
        windows.process.wait()
        self.assertFalse(windows.ready(True))
        windows.close()

    def test_a_screen_that_is_not_there(self):
        for command, good, bad in (("", "--console", "your desktop"),
                                   ("anyqube", "your desktop", "--console")):
            windows, _ = self.windows()
            windows.process.kill()
            windows.process.wait()
            with mock.patch.dict(os.environ, ANYQUBE_COMMAND=command), \
                    mock.patch("time.monotonic", side_effect=[100, 102]):
                self.assertIsNone(windows.news())
                said = windows.news()
            self.assertIn("screen :1 ended with code -9", said)
            self.assertIn(good, said)
            self.assertNotIn(bad, said)

    def test_a_lost_line_delays_ready(self):
        windows, _ = self.windows()
        windows.connected = True
        with mock.patch("time.monotonic", side_effect=lambda: now):
            for now, wanted in (100, False), (129, False), (130, True), (131, False):
                self.assertEqual(windows.ready(False), wanted, now)
        windows.close()

    def test_news(self):
        for connected, text in (False, "do not work: .* screen :1 ended with code -9"), (True, "are gone"):
            windows, call = self.windows()
            self.assertIn("0x3465a4", call.args[0])
            self.assertEqual((call.kwargs["guid_of"], call.kwargs["cookie"]), (5, b"c"))
            windows.connected = connected
            self.assertIsNone(windows.news())
            windows.process.kill()
            windows.process.wait()
            self.assertIsNone(windows.news())  # perhaps the VM ends too
            windows.since -= 1
            self.assertRegex(windows.news(), f"^[^\n]*{text}[^\n]*$")
            self.assertIsNone(windows.news())
            self.assertEqual(windows.connected, connected)

    def test_time_limit(self):
        windows, _ = self.windows()
        windows.limit = 0
        self.assertIn("answered within 300 seconds", windows.news())
        self.assertLess(windows.process.wait(5), 0)
        windows, _ = self.windows()
        windows.limit, windows.connected = 0, True
        self.assertIsNone(windows.news())

    def test_cid(self):
        with mock.patch("builtins.open"), mock.patch("fcntl.ioctl"), \
                mock.patch("random.randint", return_value=7) as pick, \
                mock.patch.object(lockdown, "in_use", return_value=False):
            self.assertEqual(run.claim_cid(guid.LAST_CID)[1], 7)
            pick.assert_called_once_with(3, 32751)

    def test_user_in_use(self):
        with mock.patch.object(lockdown, "FIRST_GUID", os.getuid()):
            self.assertTrue(lockdown.in_use(0))


if __name__ == "__main__":
    unittest.main()
