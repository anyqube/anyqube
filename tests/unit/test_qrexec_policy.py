# SPDX-License-Identifier: GPL-2.0-or-later
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import unittest

PROGRAM = pathlib.Path(__file__).resolve().parents[2] / "runner/qrexec_policy.py"
RULES = "# a comment\n\nwork test.Plain\nwork test.Arg+one\nother test.Other\n"


class Policy(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.rules = pathlib.Path(directory.name, "rules")
        self.rules.write_text(RULES)

    def ask(self, target, service, rules=None):
        env = {"ANYQUBE_QREXEC_RULES": str(self.rules) if rules is None else rules}
        return subprocess.run([PROGRAM, "--", "work", target, service], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)

    def assert_refused(self, result, reason):
        self.assertEqual((result.returncode, result.stdout), (0, "result=deny\n"))
        self.assertRegex(result.stderr, rf"\Aqrexec-policy: refused .*{reason}.*\n\Z")

    def test_allows_only_what_a_rule_names(self):
        for call in (("dom0", "test.Plain"), ("@adminvm", "test.Plain+"),
                     ("dom0", "test.Arg+one")):
            result = self.ask(*call)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(sorted(result.stdout.splitlines()), [
                "autostart=False", f"requested_target={call[0]}", "result=allow",
                "target=@adminvm", "user=DEFAULT"])
        for service in ("test.Plain+x", "test.Arg", "test.Arg+two", "test.Other", "test"):
            self.assert_refused(self.ask("dom0", service), "no rule")
        for target in ("other", "", "@default", "@dispvm", "dom0 "):
            self.assert_refused(self.ask(target, "test.Plain"), "not the host")

    def test_refuses_without_usable_rules(self):
        self.assert_refused(self.ask("dom0", "test.Plain", rules=""), "not set")
        self.assert_refused(self.ask("dom0", "test.Plain", rules="/nonexistent"), "No such file")
        unset = subprocess.run([PROGRAM, "--", "work", "dom0", "test.Plain"], env={}, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assert_refused(unset, "not set")
        for bad in ("work", "* test.Plain", "work test.Plain extra", "work +x", "w\u00f6rk a"):
            self.rules.write_text(RULES + bad + "\n", encoding="utf-8")
            self.assert_refused(self.ask("dom0", "test.Plain"), "no usable rules")

    def test_never_waits(self):
        self.rules.unlink()
        os.mkfifo(self.rules)  # a plain open would wait until the time limit
        for special in str(self.rules), "/dev/zero":
            self.assert_refused(self.ask("dom0", "test.Plain", rules=special),
                                "no usable rules: not a regular file")

    def test_time_limit(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv.pop(1)); import qrexec_policy\n"
                "qrexec_policy.read_rules = lambda: time.sleep(15)\n"
                "qrexec_policy.main()")
        result = subprocess.run([sys.executable, "-B", "-c", code, PROGRAM.parent, "--", "work",
                                 "dom0", "test.Plain"], stdout=subprocess.PIPE, timeout=20)
        self.assertEqual((result.returncode, result.stdout), (-signal.SIGALRM, b""))

    def test_hostile_names_cannot_fake_the_log(self):
        result = self.ask("a\nb\x1b[2J\udcff", "x" * 60000)
        self.assert_refused(result, "not the host")
        self.assertTrue(result.stderr[:-1].isprintable())
        self.assertLess(len(result.stderr), 300)


if __name__ == "__main__":
    unittest.main()
