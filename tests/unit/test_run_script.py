# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks what tests/runner/run.sh does before it starts anything, with harmless programs in
place of those that need root. The real guard.sh looks at a pretended computer."""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = pathlib.Path(__file__).parents[2]
SCRIPT = (TOP / "tests/runner/run.sh").read_text(encoding="utf-8")
MODES = re.search(r"^# Usage: run.sh \[(.+)\]$", SCRIPT, re.MULTILINE)[1].split("|")
QUBE = "0000: 00000002 00000000 00010000 0001 01 1 /run/qubes/qubesdb.work.sock"


class RunScript(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = pathlib.Path(folder.name)
        shutil.copytree(TOP / "tests/runner", self.top / "tests/runner")
        for name in "build/init", "build/runner_test", "build/qubesdb/src/daemon/qubesdb-daemon":
            (self.top / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy("/bin/true", self.top / name)
        (self.top / "build/initramfs/modules").mkdir(parents=True)
        (self.top / "bin").mkdir()
        self.calls = self.top / "calls"
        # As root run.sh calls timeout, otherwise sudo. Neither goes on to the real program.
        for name in "sudo", "timeout", "unshare":
            self.program(name, f'printf "%s\\n" {name} "$@" >> {self.calls}')
        self.program("cpio", "cat > /dev/null")

    def program(self, name, text):
        (self.top / "bin" / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
        (self.top / "bin" / name).chmod(0o755)

    def run_script(self, *mode, sockets="", hypervisor=""):
        """The sockets are there only in the network of this computer, as in Linux."""
        self.calls.unlink(missing_ok=True)
        self.program("cat", f"""case $1 in
            /proc/net/unix) [ "$(readlink /proc/self/ns/net)" != "{os.readlink('/proc/self/ns/net')}" ] ||
                echo "{sockets}";;
            /sys/hypervisor/type) echo "{hypervisor}";;
            *) exec /bin/cat "$@";;
        esac""")
        done = subprocess.run(
            ["bash", self.top / "tests/runner/run.sh", *mode], capture_output=True, text=True,
            timeout=30, env={**os.environ, "PATH": f"{self.top}/bin:{os.environ['PATH']}"}, check=False)
        calls = self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""
        return done.returncode, done.stderr, calls

    def test_refuses_before_anything_private_is_made(self):
        for reason, computer in (("it has sockets of QubesDB or qrexec", {"sockets": QUBE}),
                                 ("this computer runs on Xen", {"hypervisor": "xen"})):
            for mode in MODES:
                with self.subTest(mode, reason=reason):
                    status, errors, calls = self.run_script(mode, **computer)
                    self.assertEqual((status, calls), (1, ""))
                    self.assertIn(reason, errors)
                    for made in "runner-initramfs", "var-tmp":
                        self.assertFalse((self.top / "build" / made).exists())

    def test_every_test_has_a_private_network(self):
        modes = [()]  # without an argument, only the guard in the private place is called
        if self.run_script("fedora")[0] == 0:  # not on a Qubes computer, where guard.sh refuses
            modes += [(mode,) for mode in MODES]
        for mode in modes:
            with self.subTest(mode):
                status, errors, calls = self.run_script(*mode)
                self.assertEqual(status, 0, errors)
                self.assertIn("\nunshare\n--mount\n--net\n", calls)
                guard, start = (calls.index(text) for text in (
                    "\n        tests/qubesdb/guard.sh\n", "exec python3 -u tests/runner/"))
                self.assertLess(guard, start)


if __name__ == "__main__":
    unittest.main()
