# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs qrexec's own socket tests, unchanged, and two tests of our own.
Only run.sh may start this, after guard.sh."""
import os
import pathlib
import subprocess
import sys
import time
import unittest

BUILD = pathlib.Path(__file__).resolve().parents[2] / "build"
SRC = BUILD / "qrexec/src"
UPSTREAM_TESTS = {"agent": 80, "daemon": 48}  # 128 in total

sys.path.insert(0, str(SRC))
from qrexec.tests.socket import agent, daemon  # noqa: E402


class Disconnect(agent.TestAgentBase):
    def cpu_seconds(self):
        fields = pathlib.Path(f"/proc/{self.agent.pid}/stat").read_text().split()
        return (int(fields[13]) + int(fields[14])) / os.sysconf("SC_CLK_TCK")

    def test_waiting_agent_is_idle_after_disconnect(self):
        # Without a delay the agent is sometimes still starting, in another loop.
        for delay in (0.5, 0, 0, 0, 0):
            self.start_agent()
            self.connect_dom0()
            time.sleep(delay)
            self.dom0.close()
            self.dom0 = None
            time.sleep(0.3)
            start = self.cpu_seconds()
            time.sleep(1)
            used = self.cpu_seconds() - start
            print(f"processor time in 1 second after a disconnect: {used:.2f} s")
            self.assertIsNone(self.agent.poll())
            self.assertLess(used, 0.1)
            self.stop_agent()


class AgentDies(daemon.TestDaemon, agent.TestAgentBase):
    """The real daemon with the real agent. qrexec's own tests use one at a time."""

    def setUp(self):
        agent.TestAgentBase.setUp(self)
        self.daemon = None

    def client(self, command):
        env = dict(os.environ, VCHAN_DOMAIN="0", VCHAN_SOCKET_DIR=self.tempdir,
                   LD_LIBRARY_PATH=str(SRC / "libqrexec"))
        return subprocess.Popen(
            [SRC / "daemon/qrexec-client", "--socket-dir=" + self.tempdir,
             "-d", self.domain_name, f"{os.environ['USER']}:{command}"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)

    def wait_for_command(self, limit):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            with self.client("echo works") as client:
                try:
                    if client.communicate(timeout=limit)[0] == b"works\n":
                        return
                except subprocess.TimeoutExpired:
                    client.kill()
            time.sleep(0.02)
        self.fail(f"no command worked within {limit} seconds")

    def test_commands_work_after_agent_dies(self):
        self.start_agent()
        self.start_daemon()
        self.wait_for_command(10)
        running = self.client("echo started; exec sleep 60")
        self.addCleanup(running.wait)
        self.addCleanup(running.kill)
        self.assertEqual(running.stdout.readline(), b"started\n")

        start = time.monotonic()
        self.agent.kill()
        self.agent.wait()
        self.agent = None
        self.start_agent()
        self.wait_for_command(5)
        took = time.monotonic() - start
        print(f"commands work {took:.2f} s after the agent was killed")
        subprocess.run(["pkill", "-xf", "sleep 60"], check=True)  # it was still running
        self.assertLess(took, 1)


def run(suite, expected):
    result = unittest.TextTestRunner(sys.stdout, verbosity=2).run(suite)
    if result.testsRun != expected or result.skipped or not result.wasSuccessful():
        sys.exit(f"FAIL: {result.testsRun} tests ran, expected {expected}, "
                 f"{len(result.skipped)} skipped")


def run_upstream():
    """The two parts use different directories, so they can run at the same time."""
    parts = {name: subprocess.Popen([sys.executable, __file__, name], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
             for name in UPSTREAM_TESTS}
    failed = False
    for name, process in parts.items():
        print(process.communicate()[0], f"{name}: exit code {process.returncode}", sep="\n")
        failed |= process.returncode != 0
    if failed:
        sys.exit("FAIL: qrexec's own tests")


def main():
    # A Qubes computer has its own copy of these tests, and of the libraries.
    libs = subprocess.run(["ldd", SRC / "agent/qrexec-agent"], check=True, text=True,
                          env=dict(os.environ, LD_LIBRARY_PATH=f"{SRC}/libqrexec:{BUILD}"),
                          stdout=subprocess.PIPE).stdout
    if not agent.__file__.startswith(str(SRC)) or "xen" in libs:
        sys.exit("FAIL: this would run the qrexec of this computer")
    if len(sys.argv) == 1:
        run_upstream()
    # Only for the qrexec programs, not for this Python.
    os.environ["LD_PRELOAD"] = f"{BUILD}/libvchan.so {BUILD}/qrexec_adapter.so"
    # In our library a qube only talks to the host, so the tests' other qube becomes 0.
    for module in (agent, daemon):
        for value in vars(module).values():
            if getattr(value, "target_domain", None) == 43:
                value.target_domain = 0
    load = unittest.defaultTestLoader
    if len(sys.argv) > 1:
        part = sys.argv[1]
        run(load.loadTestsFromModule(globals()[part]), UPSTREAM_TESTS[part])
    else:  # alone, because these measure time
        run(unittest.TestSuite([
            Disconnect("test_waiting_agent_is_idle_after_disconnect"),
            AgentDies("test_commands_work_after_agent_dies")]), 2)


if __name__ == "__main__":
    main()
