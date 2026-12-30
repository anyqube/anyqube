# SPDX-License-Identifier: GPL-2.0-or-later
"""The scripts in tests/manual must refuse Qubes OS before they do anything. Nothing starts here."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

MANUAL = pathlib.Path(__file__).resolve().parents[1] / "manual"
SIGNS = ("/etc/qubes-release", "/etc/qubes", "/etc/qubes-rpc", "/usr/share/qubes",
         "/usr/lib/qubes", "/run/qubes/qubesdb.sock", "/run/qubes/qubesd.sock")
ON_QUBES = any(map(os.path.lexists, SIGNS))
COMMANDS = [["01-start-fedora.sh"], ["01-start-fedora.sh", "--remove"],
            ["run-private.sh", "settings", "log"]]


class Manual(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = pathlib.Path(folder.name)
        self.repo, self.root = self.dir / "repo", self.dir / "root"
        self.root.mkdir()
        shutil.copytree(MANUAL, self.repo / "tests/manual")
        (self.repo / "build/manual").mkdir(parents=True)
        (self.repo / "build/manual/file").touch()
        (self.dir / "bin").mkdir()
        for name in ("sudo", "apt", "apt-get", "curl", "git", "make", "mount", "modprobe",
                     "unshare", "dpkg-query"):
            stub = self.dir / "bin" / name
            stub.write_text(f'#!/bin/bash\necho {name} >> "{self.dir}/calls"\nexit 1\n',
                            encoding="utf-8")
            stub.chmod(0o755)

    def run_script(self, command, **env):
        """Returns the result, the stubs that were called, and whether the files are the same."""
        before = sorted(self.repo.rglob("*"))
        result = subprocess.run(
            [self.repo / "tests/manual" / command[0], *command[1:]], capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=20, check=False,
            env={**os.environ, "PATH": f"{self.dir}/bin:{os.environ['PATH']}", **env})
        calls = self.dir / "calls"
        called = set(calls.read_text(encoding="utf-8").split()) if calls.exists() else set()
        return result, called, before == sorted(self.repo.rglob("*"))

    def refuses(self, command, **env):
        result, called, same = self.run_script(command, **env)
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("REFUSED: this is a Qubes OS computer", result.stderr)
        self.assertEqual((result.stdout, called, same), ("", set(), True))

    def test_each_sign_is_enough(self):
        for sign in SIGNS:
            path = pathlib.Path(f"{self.root}{sign}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            for command in COMMANDS:
                with self.subTest(sign=sign, command=command):
                    self.refuses(command, ANYQUBE_TEST_ROOT=str(self.root))
            path.unlink()

    @unittest.skipUnless(ON_QUBES, "this is not Qubes OS")
    def test_the_other_place_cannot_prevent_the_refusal(self):
        for command in COMMANDS:
            for env in {}, {"ANYQUBE_TEST_ROOT": str(self.root)}:
                with self.subTest(command=command, env=env):
                    self.refuses(command, **env)

    @unittest.skipIf(ON_QUBES or os.getuid() == 0, "it stops earlier here")
    def test_missing_packages(self):
        """Also shows that the tests above do not pass just because the script never works."""
        result, called, same = self.run_script(COMMANDS[0])
        self.assertEqual(result.returncode, 1, result)
        self.assertNotIn("REFUSED", result.stderr)
        self.assertIn("sudo apt install qemu-system-x86 gcc", result.stderr)
        self.assertTrue(same and called <= {"dpkg-query", "modprobe"}, called)


if __name__ == "__main__":
    unittest.main()
