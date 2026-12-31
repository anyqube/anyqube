# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks what lets two tests run side by side: the random CID of tests/vsock/run.sh, and that
"make test-vm" measures no speed. Nothing here starts a VM or opens a socket."""
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

TOP = pathlib.Path(__file__).parents[2]


class Cid(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = pathlib.Path(folder.name)
        script = (TOP / "tests/vsock/run.sh").read_text(encoding="utf-8")
        for device in "/dev/kvm", "/dev/vhost-vsock":
            self.assertIn(device, script)
            script = script.replace(device, "/dev/null")
        self.program("tests/vsock/run.sh", script)
        self.program("tests/vsock/modules.sh", 'mkdir -p "$2"')
        # In place of all that needs root, a VM or vsock. The first two only note their CID.
        (self.top / "tests/vsock/host.py").write_text(
            "import sys\nprint('listening', sys.argv[1])\n", encoding="utf-8")
        self.program("build/init", "")
        self.program("build/vchan_host", 'echo "listening $1"')
        self.program("bin/qemu-system-x86_64", 'echo "$@"; echo ANYQUBE-GUEST PASS')
        self.program("bin/sudo", 'exec "$@"')
        self.program("bin/timeout", 'shift; exec "$@"')
        self.program("bin/modprobe", "")
        self.program("bin/cpio", "cat > /dev/null")

    def program(self, name, text):
        (self.top / name).parent.mkdir(parents=True, exist_ok=True)
        (self.top / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
        (self.top / name).chmod(0o755)

    def cid(self, **settings):
        """Runs run.sh and returns the CID that the VM and both programs of the host got."""
        env = {name: value for name, value in os.environ.items()
               if name not in ("ANYQUBE_CID", "GUEST_KVER")}
        done = subprocess.run(
            [self.top / "tests/vsock/run.sh"], capture_output=True, text=True, timeout=30, check=False,
            env={**env, "PATH": f"{self.top}/bin:{env['PATH']}", "GUEST_KERNEL": "/dev/null", **settings})
        self.assertEqual(done.returncode, 0, done.stderr)
        logs = [(self.top / "build" / name).read_text(encoding="utf-8")
                for name in ("guest.log", "host.log", "vchan_host.log")]
        found = {int(re.search(r"(?:guest-cid=|listening )(\d+)", log)[1]) for log in logs}
        self.assertEqual(len(found), 1, logs)
        return found.pop()

    def test_the_cid_is_random(self):
        found = [self.cid() for _ in range(3)]
        self.assertGreater(len(set(found)), 1, found)
        self.assertTrue(all(3 <= cid <= 65535 for cid in found), found)

    def test_the_cid_can_be_chosen(self):
        self.assertEqual(self.cid(ANYQUBE_CID="77"), 77)


class Measurement(unittest.TestCase):
    @staticmethod
    def commands(target):
        """What make would run for this target. It runs nothing."""
        env = {name: value for name, value in os.environ.items()
               if name not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")}
        return subprocess.run(["make", "-nB", target], cwd=TOP, env=env, capture_output=True,
                              text=True, timeout=30, check=True).stdout

    def test_only_test_memory_measures(self):
        self.assertIn("tests/memory/run.sh", self.commands("test-memory"))
        commands = self.commands("test-vm")
        scripts = set(re.findall(r"tests/\S+\.sh", commands))
        self.assertLessEqual({"tests/vsock/run.sh", "tests/runner/run.sh"}, scripts)
        for text in commands, *((TOP / name).read_text(encoding="utf-8") for name in scripts):
            self.assertNotRegex(text, "tests/memory|test-memory")


if __name__ == "__main__":
    unittest.main()
