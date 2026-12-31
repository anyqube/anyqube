# SPDX-License-Identifier: GPL-2.0-or-later
"""Which lines on the console of a qube tell the runner something."""
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import qemu  # noqa: E402


class Console(unittest.TestCase):
    def after(self, *writes):
        """The console after the qube wrote this."""
        ours, theirs = os.pipe()
        with tempfile.TemporaryFile() as log, open(ours, "rb"), open(theirs, "wb", 0) as qube:
            console = qemu.Console(ours, log)
            for data in writes:
                qube.write(data)
                console.read()
        return console

    def test_only_its_own_line_means_a_session(self):
        for writes in ([b"\r\nANYQUBE-INIT SESSION\r\n"], [b"ANYQUBE-INIT SES", b"SION\n"]):
            console = self.after(*writes)
            self.assertEqual((console.session, console.ready, console.failed), (True, False, False))
        for line in (b"ANYQUBE-INIT READY", b"ANYQUBE-INIT SESSION not", b"x ANYQUBE-INIT SESSION",
                     b"ANYQUBE-INIT SESSIO", b"one login: ", b""):
            with self.subTest(line):
                self.assertFalse(self.after(line + b"\n").session)
        self.assertFalse(self.after(b"ANYQUBE-INIT SESSION").session)  # it could go on
        self.assertTrue(self.after(b"ANYQUBE-INIT SESSION\nmore\n").session)


if __name__ == "__main__":
    unittest.main()
