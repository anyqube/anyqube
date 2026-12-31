# SPDX-License-Identifier: GPL-2.0-or-later
"""./bin/anyqube with a home folder of its own and real, empty private disks."""
import contextlib
import fcntl
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

TOP = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(TOP / "runner"))
import disks  # noqa: E402


@unittest.skipIf(os.geteuid() == 0, "it refuses root")
class AnyQube(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name)
        self.qubes = self.home / ".local/share/anyqube"

    def start(self, *arguments, top=TOP):
        return subprocess.Popen(
            [top / "bin/anyqube", *arguments], env={**os.environ, "HOME": str(self.home)},
            text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def call(self, *arguments, answer="", works=True, top=TOP):
        with self.start(*arguments, top=top) as process:
            said = process.communicate(answer, 30)[0]
        self.assertEqual(process.returncode == 0, works, said)
        self.assertNotIn("Traceback", said)
        return said

    def running(self, name):
        """The lock that the runner holds."""
        return disks.open_locked(self.qubes / name / "private.img", "r+b", fcntl.LOCK_EX)

    def files(self):
        return {str(path): path.is_file() and (path.stat().st_mtime_ns, path.stat().st_size)
                for path in self.home.rglob("*")}

    def settings(self, name):
        return json.loads((self.qubes / name / "settings.json").read_text(encoding="utf-8"))

    def test_create(self):
        self.qubes.mkdir(parents=True, mode=0o755)
        self.call("create", "work")
        self.call("create", "big", "--memory", "4G", "--disk", "300M", "--no-network")
        self.assertEqual(self.settings("work"), {"version": 1})
        self.assertEqual(self.settings("big"), {"version": 1, "memory": 4096, "network": False})
        for folder in self.qubes, self.qubes / "work":
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        disk = (self.qubes / "work/private.img").stat()
        self.assertEqual(disk.st_size, 10 << 30)
        self.assertLess(disk.st_blocks * 512, 200 << 20)
        self.assertEqual((self.qubes / "big/private.img").stat().st_size, 300 << 20)
        with self.running("work") as file:
            self.assertEqual(disks.header(file)[0x78:0x88], disks.LABEL)

    def test_create_refuses(self):
        self.call("create", "work", "--disk", "256M")
        (self.qubes / "file").write_text("mine", encoding="utf-8")
        (self.qubes / "empty").mkdir()
        (self.qubes / "link").symlink_to(self.home / "nowhere")
        before = self.files()
        for name in "work", "file", "empty", "link":
            with self.subTest(name):
                self.assertIn("already exists", self.call("create", name, works=False))
        for name in "../out", "/tmp/out", ".", "", "a/b", "a b", "dom0", "ro", "a" * 32, "a\n":
            for command in "create", "delete":
                with self.subTest(name, command=command):
                    self.assertIn("bad qube name", self.call(command, name, works=False))
        for option in ("--memory", "0G"), ("--memory", "2"), ("--disk", "1M"), ("--disk", "2000G"):
            with self.subTest(option):
                self.assertIn("is not a size", self.call("create", "new", *option, works=False))
        self.assertEqual(self.files(), before)

    def test_failed_create_leaves_nothing(self):
        top = self.home / "checkout"
        for name in "bin", "runner", "template":
            shutil.copytree(TOP / name, top / name)
        (top / "template/new-private.sh").write_text("#!/bin/bash\ntouch \"$1\"; exit 1\n",
                                                     encoding="utf-8")
        self.call("create", "work", works=False, top=top)
        self.assertEqual(list(self.qubes.iterdir()), [])

    def test_list(self):
        self.assertIn("no qube yet", self.call("list"))
        self.assertFalse(self.qubes.exists())
        for name in "one", "two":
            self.call("create", name, "--disk", "256M")
        (self.qubes / "half").mkdir()
        with self.running("two"):
            lines = [line.split()[:2] for line in self.call("list").splitlines()]
        self.assertEqual(lines, [["half", "incomplete:"], ["one", "stopped"], ["two", "running"]])
        with disks.open_locked(self.qubes / "one/private.img", "rb", fcntl.LOCK_SH):
            self.assertEqual(self.call("list").count("stopped"), 2)  # another list looks at it too

    def test_delete_asks(self):
        self.call("create", "work", "--disk", "256M")
        self.call("create", "other", "--disk", "256M")
        before = self.files()
        for answer in "", "\n", "y\n", "no\n", "YES!\n", "work\n":
            with self.subTest(answer):
                said = self.call("delete", "work", answer=answer, works=False)
                self.assertIn("Delete the qube work ", said)
                self.assertIn("kept work", said)
        self.assertEqual(self.files(), before)
        self.call("delete", "work", answer="yes\n")
        self.assertEqual([path.name for path in self.qubes.iterdir()], ["other"])
        said = self.call("delete", "work", answer="yes\n", works=False)
        self.assertIn("anyqube list", said)
        self.assertIn("anyqube create work", said)

    def test_delete_and_a_running_qube(self):
        self.call("create", "work", "--disk", "256M")
        with self.running("work"):
            said = self.call("delete", "work", answer="yes\n", works=False)
            self.assertIn("in use", said)
            self.assertNotIn("Type yes", said)
        for answer, exists in ("no\n", True), ("yes\n", False):
            with self.start("delete", "work") as process:
                said = process.stdout.readline()  # the question is open
                self.assertIn("Delete the qube work", said)
                with self.assertRaisesRegex(ValueError, "in use"):
                    self.running("work")  # so the runner cannot start it
                process.communicate(answer, 30)
            self.assertEqual((self.qubes / "work").exists(), exists)

    def test_delete_stays_inside(self):
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "private.img").write_text("mine", encoding="utf-8")
        self.call("create", "work", "--disk", "256M")
        (self.qubes / "work/folder").symlink_to(outside)
        (self.qubes / "work/private.img").unlink()
        (self.qubes / "work/private.img").symlink_to(outside / "private.img")
        (self.qubes / "link").symlink_to(outside)
        self.assertIn("is a link", self.call("delete", "link", answer="yes\n", works=False))
        self.call("delete", "work", answer="yes\n")
        self.assertFalse((self.qubes / "work").exists())
        self.assertEqual((outside / "private.img").read_text(encoding="utf-8"), "mine")

    def test_delete_notices_another_disk(self):
        for name in "other", "work":
            self.call("create", name, "--disk", "256M")
        (self.qubes / "half").mkdir()
        for name in "work", "half":  # a disk is replaced, and one appears
            with self.subTest(name), self.start("delete", name) as process:
                self.assertIn("Delete the qube", process.stdout.readline())
                shutil.copy(self.qubes / "other/private.img", self.home / "new")
                disk = (self.home / "new").rename(self.qubes / name / "private.img")
                with self.running(name):
                    self.assertIn(f"private disk of {name} was changed", process.communicate("yes\n", 30)[0])
                self.assertNotEqual(process.returncode, 0)
                self.assertTrue(disk.exists())

    def test_delete_waits_for_its_turn(self):
        self.call("create", "work", "--disk", "256M")
        outside = self.home / "outside"
        outside.mkdir()
        half = self.qubes / "half"
        for change, said in (
                (None, "deleted work"), (lambda: None, "half is gone"), (half.touch, "half is gone"),
                (lambda: half.symlink_to(self.home / "nowhere"), "is a link"),
                (lambda: half.symlink_to(outside), "is a link")):
            name = "half" if change else "work"
            if change:
                half.unlink(missing_ok=True)
                half.mkdir()
            turn = os.open(self.qubes, os.O_RDONLY)
            fcntl.flock(turn, fcntl.LOCK_EX)
            with self.subTest(said), self.start("delete", name) as process:
                try:
                    self.assertIn("Delete the qube", process.stdout.readline())
                    process.stdin.write("yes\n")
                    process.stdin.flush()
                    with self.assertRaises(subprocess.TimeoutExpired):
                        process.wait(1)
                    self.assertTrue((self.qubes / name).exists())
                    if change:  # something else takes the place of the folder
                        half.rmdir()
                        change()
                finally:
                    os.close(turn)
                self.assertIn(said, process.communicate(timeout=30)[0])
        self.assertTrue(outside.exists())

    def test_delete_names_what_is_wrong_with_the_disk(self):
        for name, make in ("pipe", os.mkfifo), ("folder", os.mkdir):
            (self.qubes / name).mkdir(parents=True)
            make(self.qubes / name / "private.img")
            with self.subTest(name):
                said = self.call("delete", name, answer="yes\n", works=False)
                self.assertIn("not a regular file", said)
                self.assertNotIn("stop the qube", said)

    def test_failed_create_spares_a_newer_qube(self):
        top = self.home / "checkout"
        for name in "bin", "runner", "template":
            shutil.copytree(TOP / name, top / name)
        (top / "template/new-private.sh").write_text(
            '#!/bin/bash\ncd "$HOME"; touch began\n'
            'for _ in {1..200}; do [ ! -e go ] || exit 1; sleep 0.1; done\n', encoding="utf-8")
        with self.start("create", "work", top=top) as first:
            while not (self.home / "began").exists() and first.poll() is None:
                time.sleep(0.05)
            others = []
            for arguments in ("delete", "work"), ("create", "work", "--disk", "256M"):
                others.append(self.start(*arguments))
                others[-1].stdin.write("yes\n")
                others[-1].stdin.flush()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    others[-1].wait(1)  # they may have to wait for the first one
            (self.home / "go").touch()
            first.communicate(timeout=30)
        for process in others:
            with process:
                process.communicate(timeout=30)
        self.assertEqual((first.returncode, others[1].returncode), (1, 0))
        self.assertTrue((self.qubes / "work/private.img").exists())

    def test_refuses_root(self):
        code = ("import os, runpy, sys; os.geteuid = lambda: 0; sys.argv = sys.argv[1:]; "
                "runpy.run_path(sys.argv[0], run_name='__main__')")
        for arguments in ("create", "work"), ("list",), ("delete", "work"):
            with self.subTest(arguments):
                done = subprocess.run(
                    [sys.executable, "-c", code, TOP / "bin/anyqube", *arguments], text=True,
                    env={**os.environ, "HOME": str(self.home)}, capture_output=True, check=False,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(done.returncode, 1)
                self.assertIn("without sudo", done.stderr)
        self.assertFalse(self.qubes.exists())

    def test_qubes_outlive_the_checkout(self):
        top = self.home / "checkout"
        for name in "bin", "runner", "template":
            shutil.copytree(TOP / name, top / name)
        shutil.copy(TOP / "Makefile", top)
        self.call("create", "work", "--disk", "256M", top=top)
        before = {k: v for k, v in self.files().items() if k.startswith(str(self.qubes))}
        subprocess.run(["make", "clean"], cwd=top, check=True, capture_output=True)
        moved = top.rename(self.home / "moved")
        self.assertIn("stopped", self.call("list", top=moved))
        shutil.rmtree(moved)
        self.assertIn("stopped", self.call("list"))
        self.assertEqual({k: v for k, v in self.files().items()
                          if k.startswith(str(self.qubes))}, before)


if __name__ == "__main__":
    unittest.main()
