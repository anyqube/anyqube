# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks what tests/runner/run.sh does before it starts anything, with harmless programs in
place of those that need root. The real guard.sh looks at a pretended computer."""
import os
import pathlib
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

TOP = pathlib.Path(__file__).parents[2]
SCRIPT = (TOP / "tests/runner/run.sh").read_text(encoding="utf-8")
MODES = re.search(r"^# Usage: run.sh \[(.+)\]$", SCRIPT, re.MULTILINE)[1].split("|")
QUBE = "0000: 00000002 00000000 00010000 0001 01 1 /run/qubes/qubesdb.work.sock"
QUBES_PATHS = ("/dev/xen", "/proc/xen", "/etc/qubes-rpc", "/etc/qubes", "/etc/qubes-release",
               "/usr/lib/qubes", "/var/run/qubes", "/var/run/qubes-service")
# Every bash of the test reads this first. The scripts then ask it for the paths of Qubes, and
# do not look at the real ones: "[" answers from $FOUND, and "*" finds nothing.
PRETEND = """set -f
[() {
    case "${1-} ${2-}" in
        -[eL]\\ /*qubes*|-[eL]\\ /*xen*) builtin [ "$1 $2" = "$FOUND" ];;
        *) builtin [ "$@";;
    esac
}
"""
# In place of the real test. Like sudo it closes all but the first three files.
WAITS = """exec python3 -c '
import os, pathlib, time
os.closerange(3, 1024)
pathlib.Path("started").touch()
end = time.monotonic() + 60
while not os.path.exists("go") and time.monotonic() < end:
    time.sleep(0.01)
'"""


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
        self.program("stat", "exit 1")  # it would look for the sockets of this computer
        (self.top / "pretend").write_text(PRETEND, encoding="utf-8")

    def program(self, name, text):
        (self.top / "bin" / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
        (self.top / "bin" / name).chmod(0o755)

    def environment(self, found=""):
        return {**os.environ, "PATH": f"{self.top}/bin:{os.environ['PATH']}",
                "BASH_ENV": f"{self.top}/pretend", "FOUND": found}

    def run_script(self, *mode, sockets="", hypervisor="", found=""):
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
            timeout=30, env=self.environment(found), check=False)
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

    def test_refuses_each_path_of_qubes(self):
        for path in QUBES_PATHS:
            for kind in "-e", "-L":  # -L alone: a link to nothing
                with self.subTest(path, kind=kind):
                    status, errors, calls = self.run_script("fedora", found=f"{kind} {path}")
                    self.assertEqual((status, calls), (1, ""))
                    self.assertIn(f"this is a Qubes computer: it has {path}\n", errors)
                    self.assertFalse((self.top / "build/var-tmp").exists())

    def start(self, top):
        """Starts run.sh in this checkout and returns when its test runs."""
        for name in "started", "go":
            (top / name).unlink(missing_ok=True)
        for name in "sudo", "timeout":
            self.program(name, WAITS)
        run = subprocess.Popen(["bash", top / "tests/runner/run.sh"], env=self.environment(),
                               stdout=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(self.kill_all, run)
        end = time.monotonic() + 20
        while not ((top / "started").exists() and (top / "build/runner.log").exists()):
            self.assertIsNone(run.poll())
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        return run

    @staticmethod
    def kill_all(run):
        try:
            os.killpg(run.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        run.wait()

    def check_refused(self):
        def files():
            return {path: (path.lstat().st_mtime_ns, path.is_file() and path.read_bytes())
                    for path in (self.top / "build").rglob("*")}
        (self.top / "build/var-tmp/used").write_text("by the first", encoding="utf-8")
        before = files()
        for mode in [()] + [(mode,) for mode in MODES]:
            with self.subTest(mode):
                status, errors, calls = self.run_script(*mode)
                self.assertEqual((status, calls), (1, ""))
                self.assertIn("a test already runs in this checkout", errors)
                self.assertEqual(files(), before)

    def start_next(self):
        """The processes of the last test may need a moment to end."""
        for name in "sudo", "timeout":
            self.program(name, "exit 0")
        end = time.monotonic() + 10
        while (done := self.run_script())[0] and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(done[0], 0, done[1])

    def test_a_second_test_in_the_checkout_is_refused(self):
        first = self.start(self.top)
        self.check_refused()
        (self.top / "go").touch()
        self.assertEqual(first.wait(20), 0)
        self.start_next()

    def test_the_next_test_starts_after_a_killed_one(self):
        self.kill_all(self.start(self.top))
        self.start_next()

    def test_refuses_while_the_rest_of_a_killed_test_runs(self):
        first = self.start(self.top)
        first.kill()  # only run.sh
        first.wait()
        self.check_refused()
        (self.top / "go").touch()
        self.start_next()

    def test_two_checkouts_run_side_by_side(self):
        other = self.top / "other"
        shutil.copytree(self.top, other)
        runs = [self.start(top) for top in (self.top, other)]
        self.assertEqual([run.poll() for run in runs], [None, None])
        for top in self.top, other:
            (top / "go").touch()
        self.assertEqual([run.wait(20) for run in runs], [0, 0])

    def test_every_test_has_a_private_network(self):
        # Without an argument, only the guard in the private place is called.
        for mode in [()] + [(mode,) for mode in MODES]:
            with self.subTest(mode):
                status, errors, calls = self.run_script(*mode)
                self.assertEqual(status, 0, errors)
                self.assertIn("\nunshare\n--mount\n--net\n", calls)
                guard, start = (calls.index(text) for text in (
                    "\n        tests/qubesdb/guard.sh\n", "exec python3 -u tests/runner/"))
                self.assertLess(guard, start)


if __name__ == "__main__":
    unittest.main()
