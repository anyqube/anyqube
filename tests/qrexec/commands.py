# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs commands and services between the real qrexec programs of a host and a qube, with
our rule program. The stand-in of tests/qubesdb takes the place of vsock.
Only run.sh may start this, after guard.sh."""
import errno
import os
import pathlib
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
SRC = BUILD / "qrexec/src"
POLICY_SOCKET = pathlib.Path("/run/qubes/policy.sock")
HOST, QUBE, STRANGER = 2, 4242, 4243  # CIDs
REFUSED = 126
RULES = "fake-qube test.Allowed\nother-qube test.Unnamed\n"
SERVICE = """#!/bin/sh
read -r line
echo "$QREXEC_REMOTE_DOMAIN sent $line"
touch {ran}
exit 7
"""
ALLOW = """#!/bin/sh
printf 'user=x\\nresult=allow\\ntarget=dom0\\nrequested_target=dom0\\nautostart=False\\n'
"""


class Commands(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = pathlib.Path(directory.name)
        self.ran = self.dir / "ran"
        self.policy = self.dir / "policy"
        self.policy.symlink_to(ROOT / "runner/qrexec_policy.py")
        (self.dir / "rules").write_text(RULES)
        (self.dir / "services").mkdir()
        for name in ("test.Allowed", "test.Unnamed"):
            self.script(self.dir / "services" / name, SERVICE.format(ran=self.ran))
        # The daemon would ask this socket before our program.
        self.assertFalse(POLICY_SOCKET.exists())
        self.addCleanup(lambda: self.assertFalse(POLICY_SOCKET.exists()))

    @staticmethod
    def script(path, text):
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def popen(self, cid, program, *args, seen=None, **options):
        env = dict(os.environ, STANDIN_CID=str(cid), STANDIN_SEEN_CID=str(seen or cid),
                   LD_LIBRARY_PATH=f"{SRC}/libqrexec:{BUILD}",
                   LD_PRELOAD=f"{BUILD}/libvchan.so {BUILD}/standin.so",
                   QREXEC_STARTUP_TIMEOUT="10")
        if cid == HOST:
            env.update(QREXEC_SERVICE_PATH=str(self.dir / "services"),
                       ANYQUBE_QREXEC_RULES=str(self.dir / "rules"))
        process = subprocess.Popen([SRC / program, *args], env=env, **options)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def start(self, name, *args, **options):
        with open(self.dir / f"{name}.log", "ab") as log:
            return self.popen(*args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                              **options)

    def start_agent(self, **options):
        return self.start("agent", QUBE, "agent/qrexec-agent", "--no-fork-server",
                          f"--agent-socket={self.dir}/agent.sock", **options)

    def start_daemon(self, **options):
        return self.start("daemon", HOST, "daemon/qrexec-daemon", "--direct",
                          f"--socket-dir={self.dir}", f"--policy-program={self.policy}",
                          "--uuid=00000000-0000-0000-0000-000000004242",
                          str(QUBE), "fake-qube", os.environ["USER"], **options)

    def start_both(self):
        both = self.start_agent(), self.start_daemon()
        self.wait_until(lambda: self.run_command("echo ready") == (0, b"ready\n"))
        return both

    def wait_until(self, done):
        end = time.monotonic() + 20
        while not done():
            self.assertLess(time.monotonic(), end, self.log("daemon") + self.log("agent"))
            time.sleep(0.05)

    def log(self, name):
        return (self.dir / f"{name}.log").read_text(errors="replace")

    def client(self, command):
        return self.popen(HOST, "daemon/qrexec-client", f"--socket-dir={self.dir}",
                          "-d", "fake-qube", f"{os.environ['USER']}:{command}",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)

    def run_command(self, command, data=b""):
        client = self.client(command)
        output = client.communicate(data, timeout=60)[0]
        return client.returncode, output

    def call(self, target, service, *options):
        """The qube calls a service. Returns the exit code, the output and whether it ran."""
        self.ran.unlink(missing_ok=True)
        client = self.popen(QUBE, "agent/qrexec-client-vm", *options,
                            f"--agent-socket={self.dir}/agent.sock", target, service,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        output = client.communicate(b"hello\n", timeout=20)[0]
        return client.returncode, output, self.ran.exists()

    def assert_allowed(self):
        self.assertEqual(self.call("dom0", "test.Allowed"),
                         (7, b"fake-qube sent hello\n", True))

    def test_output_and_exit_code(self):
        self.start_both()
        self.assertEqual(self.run_command("cat; exit 42", b"input"), (42, b"input"))

    def test_40_commands_at_once(self):
        self.start_both()
        (self.dir / "at").mkdir()
        # Each command waits until all 40 run.
        clients = [self.client(f"cd {self.dir}/at; touch {n}; until [ $(ls | wc -l) = 40 ]; "
                               f"do sleep 0.1; done; cat; exit {n}") for n in range(40)]
        for n, client in enumerate(clients):
            output = client.communicate(b"input %d" % n, timeout=60)[0]
            self.assertEqual((client.returncode, output), (n, b"input %d" % n))

    def test_20_mb_in_each_direction(self):
        self.start_both()
        data = os.urandom(20 * 1000 * 1000)
        code, output = self.run_command("cat; exit 3", data)
        self.assertEqual((code, len(output)), (3, len(data)))
        self.assertTrue(output == data)  # assertEqual would print it

    def test_service_needs_a_rule(self):
        self.start_both()
        self.assert_allowed()
        for target, service, *options in (
                ("dom0", "test.Unnamed"), ("dom0", "test.Allowed+argument"),
                ("dom0", "test.Unnamed", "--source-qube=other-qube"),  # a lie
                ("other-qube", "test.Allowed"), ("@default", "test.Allowed")):
            with self.subTest(target=target, service=service, options=options):
                self.assertEqual(self.call(target, service, *options), (REFUSED, b"", False))
                self.assertIn(f"qrexec-policy: refused {service} from fake-qube to {target}: ",
                              self.log("daemon"))
        self.assertEqual(self.log("daemon").count("qrexec-policy: refused"), 5)

    def test_placeholder_leads_to_our_rule_program(self):
        """The runner puts a file of root in place of policy.sock. See runner/lockdown.py."""
        self.addCleanup(POLICY_SOCKET.unlink)
        POLICY_SOCKET.touch(0o600)
        self.start_both()
        # The daemon is not root, so it may not open root's file. Mode 0 stands for that.
        for number, (mode, error) in enumerate(((0o600, errno.ECONNREFUSED), (0, errno.EACCES)), 1):
            with self.subTest(mode=mode), socket.socket(socket.AF_UNIX) as probe:
                POLICY_SOCKET.chmod(mode)
                self.assertEqual(probe.connect_ex(str(POLICY_SOCKET)), error)
                self.assert_allowed()
                self.assertEqual(self.call("dom0", "test.Unnamed"), (REFUSED, b"", False))
                self.assertEqual(self.log("daemon").count("qrexec-policy: refused"), number)

    def test_missing_or_crashed_rule_program_refuses(self):
        self.start_both()
        self.script(self.policy, ALLOW)  # this answer is good enough for the daemon
        self.assert_allowed()
        for end in ("exit 1", "kill -KILL $$"):
            with self.subTest(end=end):
                self.script(self.policy, ALLOW + end)
                self.assertEqual(self.call("dom0", "test.Allowed"), (REFUSED, b"", False))
        self.policy.unlink()
        self.assertEqual(self.call("dom0", "test.Allowed"), (REFUSED, b"", False))

    def test_qube_ignores_a_daemon_with_the_wrong_cid(self):
        self.start_agent()
        self.assertNotEqual(self.start_daemon(seen=STRANGER).wait(timeout=20), 0)
        self.assertIn(f"connection from CID {STRANGER}", self.log("agent"))
        self.assertFalse((self.dir / f"qrexec.{QUBE}").exists())
        self.start_daemon()  # the same agent still serves the real host
        self.wait_until(lambda: self.run_command("echo ready") == (0, b"ready\n"))

    def test_host_gives_nothing_to_a_qube_with_the_wrong_cid(self):
        self.start_agent(seen=STRANGER)  # the host connects to it, then it connects back
        self.start_daemon()
        self.wait_until((self.dir / f"qrexec.{QUBE}").exists)
        client = self.client(f"cat > {self.dir}/stolen; echo fake")
        with self.assertRaises(subprocess.TimeoutExpired):
            client.communicate(b"secret", timeout=3)
        client.kill()
        output, errors = client.communicate()
        self.assertEqual(output, b"")
        self.assertIn(b"connection from CID %d" % STRANGER, errors)
        self.assertFalse((self.dir / "stolen").exists())

    def test_works_again_after_both_restart(self):
        for process in self.start_both():
            process.kill()
            process.wait()
        self.start_both()
        self.assertEqual(self.run_command("cat; exit 5", b"again"), (5, b"again"))
        self.assert_allowed()


def setUpModule():
    libs = subprocess.run(["ldd", SRC / "agent/qrexec-agent", SRC / "daemon/qrexec-daemon"],
                          env=dict(os.environ, LD_LIBRARY_PATH=f"{SRC}/libqrexec:{BUILD}"),
                          check=True, text=True, stdout=subprocess.PIPE).stdout
    if "xen" in libs or libs.count(f"{BUILD}/libvchan.so") != 2:
        raise RuntimeError("this would use the vchan library of this computer")


if __name__ == "__main__":
    unittest.main(verbosity=2)
