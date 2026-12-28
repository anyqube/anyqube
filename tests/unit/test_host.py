# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import socket
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "vsock"))
import host  # noqa: E402


class HostTest(unittest.TestCase):
    def setUp(self):
        self.ours, self.theirs = socket.socketpair()
        self.ours.settimeout(5)
        self.addCleanup(self.ours.close)
        self.addCleanup(self.theirs.close)

    def test_port_scheme(self):
        self.assertEqual(host.host_port(3, 111), 196719)
        for cid, port in ((2, 111), (0x10000, 111), (3, 0), (3, 0x10000)):
            with self.assertRaises(ValueError):
                host.host_port(cid, port)

    def test_c_client_and_python_host_agree(self):
        with subprocess.Popen([ROOT / "build/unix_client"], stdin=self.theirs) as client:
            self.assertTrue(host.answer(self.ours, 4242))
            self.assertEqual(client.wait(5), 0)

    def test_wrong_greeting_is_refused(self):
        self.theirs.sendall(b"x" * len(host.HELLO))
        self.assertFalse(host.answer(self.ours, 4242))

    def test_short_greeting_is_refused(self):
        self.theirs.sendall(b"any")
        self.theirs.shutdown(socket.SHUT_WR)
        self.assertFalse(host.answer(self.ours, 4242))


if __name__ == "__main__":
    unittest.main()
