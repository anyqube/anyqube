# SPDX-License-Identifier: GPL-2.0-or-later
"""./bin/anyqube with a home folder of its own and real, empty private disks."""
import contextlib
import fcntl
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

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

    def checkout(self):
        """A checkout in which "make" has built everything, and a sudo that only says what it got.
        It fails in any other folder than /, because that could be on a USB disk."""
        top = self.home / "check out"
        for name in "bin", "runner", "template":
            shutil.copytree(TOP / name, top / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("programs/initrd", "programs/qubes-guid", "programs/qubesdb-daemon",
                     "template/done"):
            (top / "build" / name).parent.mkdir(parents=True, exist_ok=True)
            (top / "build" / name).touch()
        (top / "build/programs/qubesdb-daemon").chmod(0o755)
        for path in top, *top.rglob("*"):
            path.chmod(path.stat().st_mode | (0o055 if path.is_dir() else 0o044))
        (self.home / "programs").mkdir()
        (self.home / "programs/sudo").write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            "print(json.dumps(sys.argv[1:]))\nsys.exit(os.getcwd() != '/')\n",
            encoding="utf-8")
        for name in "qemu-system-x86_64", "passt", "nft", "tmux":
            (self.home / "programs" / name).write_text("#!/bin/sh\n", encoding="utf-8")
        for path in (self.home / "programs").iterdir():
            path.chmod(0o755)
        # A test needs no KVM and no screen.
        source = top / "runner/packages.py"
        text = source.read_text(encoding="utf-8")
        self.assertEqual(text.count('"/dev/kvm"'), 1)
        source.write_text(text.replace('"/dev/kvm"', f'"{self.home}/kvm"'), encoding="utf-8")
        (self.home / "kvm").touch()
        (self.home / "cookies").write_bytes(
            b"\1\0" + b"".join(bytes([0, len(part)]) + part for part in (b"h", b"1", b"K", b"c")))
        path = mock.patch.dict(os.environ, PATH=f"{self.home}/programs:{os.environ['PATH']}",
                               DISPLAY=":1", XAUTHORITY=f"{self.home}/cookies")
        path.start()
        self.addCleanup(path.stop)
        return top

    def test_start(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        self.call("create", "big", "--disk", "256M", "--memory", "4G", "--no-network",
                  "--color", "blue")
        self.call("create", "text", "--disk", "256M", "--no-windows")
        before = self.files()
        for name, memory, network, windows, label, *options in (
                ("work", 2048, True, True, "red"), ("big", 4096, False, True, "blue"),
                ("text", 2048, True, False, "red"),
                ("big", 4096, False, False, "blue", "--no-windows")):
            got = json.loads(self.call("start", *options, name, top=top))
            settings = json.loads(got.pop(-4))
            self.assertEqual(got, [
                "--", "unshare", "--mount", "--propagation", "slave", "bash",
                f"{top}/runner/enter.sh", str(top), name,
                "./bin/anyqube", "run.py", f"/run/anyqube-files/settings/{name}"])
            build = "/run/anyqube-files/checkout/build"
            self.assertEqual(settings, {
                "version": 1, "memory": memory, "network": network, "windows": windows,
                "label": label, "kernel": f"{build}/template/vmlinuz", "initrd": f"{build}/programs/initrd",
                "template": f"{build}/template/root.img",
                "modules": f"{build}/template/modules.img",
                "private": f"{self.qubes}/{name}/private.img"})
        self.assertEqual({k: v for k, v in self.files().items() if "__pycache__" not in k},
                         {k: v for k, v in before.items() if "__pycache__" not in k})

    def test_every_color(self):
        top = self.checkout()
        for color in "red", "orange", "yellow", "green", "gray", "blue", "purple", "black":
            self.call("create", color, "--disk", "256M", "--color", color)
            self.assertEqual(self.settings(color)["label"], color)
            self.assertIn(f'\\"label\\": \\"{color}\\"', self.call("start", color, top=top))
        self.assertIn("invalid choice", self.call("create", "x", "--color", "pink", works=False))
        self.assertFalse((self.qubes / "x").exists())

    def test_an_unknown_color_never_reaches_sudo(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        settings = self.qubes / "work/settings.json"
        settings.write_text('{"version": 1, "label": "pink"}', encoding="utf-8")
        for options in (), ("--no-windows",):
            said = self.call("start", *options, "work", works=False, top=top)
            for text in str(settings), "pink", "purple":
                self.assertIn(text, said)

    def test_start_without_a_screen(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        for display in "", "localhost:10.0":  # over SSH, without and with -X
            with self.subTest(display), mock.patch.dict(os.environ, DISPLAY=display):
                said = self.call("start", "work", works=False, top=top)
                for text in ("no desktop", "SSH", "./bin/anyqube start --no-windows work",
                             "./bin/anyqube terminal work"):
                    self.assertIn(text, said)
                self.assertNotIn("unshare", said)  # nothing reached sudo
                self.assertIn("unshare", self.call("start", "--no-windows", "work", top=top))

    def test_start_names_what_is_missing(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        (self.home / "kvm").rename(self.home / "no-kvm")
        said = self.call("start", "work", works=False, top=top)
        self.assertIn("needs KVM", said)
        self.assertIn("virtualization", said)
        (self.home / "no-kvm").rename(self.home / "kvm")
        source = top / "runner/packages.py"
        source.write_text(source.read_text(encoding="utf-8").replace(
            '"passt": "passt"', '"passt": "no-such-program"'), encoding="utf-8")
        self.assertIn("sudo apt install passt",
                      self.call("start", "work", works=False, top=top))

    def test_start_refuses(self):
        top = self.checkout()
        self.assertIn("anyqube create work", self.call("start", "work", works=False, top=top))
        self.call("create", "work", "--disk", "256M")
        with self.running("work"):
            found = self.call("start", "work", works=False, top=top)
            self.assertIn("already running", found)
            self.assertIn("sudo fuser -k -KILL /run/anyqube/work.lock", found)
        settings = self.qubes / "work/settings.json"
        deep = '{"memory": ' + "[" * 1000000 + "]" * 1000000 + "}"  # too deep for Python
        for text, reason in (('{"version": 1, "kernel": "/etc/passwd"}', "may hold only"),
                             ('{"windows": "no"}', "may hold only"),
                             ('{"windows": 1}', "may hold only"), ('{"label": 3}', "may hold only"),
                             ("[]", "may hold only"), ('{"memory": [2048]}', "may hold only"),
                             ("{", "Expecting"), (deep, "while decoding a JSON"),
                             ('{"version": 1, "version": 1}', "same key twice")):
            settings.write_text(text, encoding="utf-8")
            with self.subTest(text[:50]):
                said = self.call("start", "work", works=False, top=top)
                self.assertIn(f"{settings}", said)
                self.assertIn(reason, said)
        settings.unlink()
        self.assertIn("settings are missing", self.call("start", "work", works=False, top=top))

    def test_a_bad_name_never_reaches_root(self):
        top = self.checkout()
        for name in "../out", str(self.home / "out"), ".hidden", "a b", "dom0", "ro", "a" * 32, "a\n":
            (self.qubes / name).mkdir(parents=True)  # only the name is wrong
            (self.qubes / name / "private.img").touch()
            (self.qubes / name / "settings.json").write_text('{"version": 1}', encoding="utf-8")
            for command in ("start", name), ("run", name, "ls"), ("terminal", name):
                with self.subTest(command), \
                        self.running(name) if command[0] != "start" else contextlib.nullcontext():
                    said = self.call(*command, works=False, top=top)
                    self.assertIn("bad qube name", said)
                    self.assertNotIn("unshare", said)
        for name in "", "..", ".", "../out", "a/b", "/tmp/out":  # without sudo it can do no more
            with self.subTest(name):
                done = subprocess.run(["bash", TOP / "runner/enter.sh", top, name, "{}",
                                       "anyqube", "run.py"],
                                      capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, 1)
                self.assertIn("bad qube name", done.stderr)

        for command in "", "anyqube; id", "\x1b[2J", "bin/anyqube":
            done = subprocess.run(["bash", TOP / "runner/enter.sh", top, "work", "{}", command,
                                   "run.py"], capture_output=True, text=True, check=False)
            self.assertEqual((done.returncode, done.stderr), (1, "enter.sh: bad command name\n"))

    def test_hints_name_the_command_that_works(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        (self.home / "links").mkdir()
        (self.home / "links/anyqube").symlink_to(top / "bin/anyqube")
        (self.home / "other").mkdir()
        shutil.copy2(TOP / "bin/anyqube", self.home / "other")  # that of another checkout
        for folder, first in ((None, "./bin/anyqube"), (top / "bin", "anyqube"),
                              (self.home / "links", "anyqube"),
                              (self.home / "other", "./bin/anyqube")):
            path = os.environ["PATH"] if folder is None else f"{folder}:{os.environ['PATH']}"
            with self.subTest(folder), mock.patch.dict(os.environ, PATH=path):
                self.assertTrue(self.call("--help", top=top).startswith(f"usage: {first} "))
                self.assertIn(f"with {first} list, or create it first: {first} create none",
                              self.call("start", "none", works=False, top=top))
                self.assertIn(f"terminal: {first} start work",
                              self.call("terminal", "work", works=False, top=top))
                self.assertEqual(json.loads(self.call("start", "work", top=top))[10], first)
                with mock.patch.dict(os.environ, DISPLAY=""):
                    said = self.call("start", "work", works=False, top=top)
                self.assertIn(f"windows: {first} start --no-windows work. In another terminal, "
                              f"{first} terminal work", said)
                with mock.patch.dict(os.environ):
                    empty = self.home / "empty"
                    empty.mkdir(exist_ok=True)
                    said = subprocess.run([top / "bin/anyqube", "list"], text=True, check=True,
                                          env={**os.environ, "HOME": str(empty)},
                                          capture_output=True).stdout
                self.assertIn(f"Create one: {first} create NAME", said)

    def test_a_link_in_the_checkout(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        private = self.home / "private"
        private.mkdir()
        for path in (top / name for name in ("build/programs", "build/template", "build", "runner")):
            for mode in 0o755, 0:
                path.rename(private / "real")
                path.symlink_to(private / "real")
                private.chmod(mode)
                with self.subTest(path, mode=mode):
                    said = self.call("start", "work", works=False, top=top)
                    if path.name == "runner" and not mode:  # then no command works
                        self.assertIn(f"{path}, which must be a real folder", said)
                        self.assertIn(f"{path}, which", self.call("list", works=False, top=top))
                    else:
                        self.assertIn(f"{path} is a link", said)
                private.chmod(0o755)
                path.unlink()
                (private / "real").rename(path)
        self.call("start", "work", top=top)

    def test_what_python_keeps_may_be_private(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        kept = top / "runner/__pycache__"
        kept.mkdir(exist_ok=True)
        (kept / "x.pyc").touch(mode=0o600)
        (kept / "x.pyc").chmod(0o600)
        kept.chmod(0o700)
        self.call("start", "work", top=top)

    def test_programs_that_cannot_be_used(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        for path, mode in ((top, 0o700), (top / "build", 0o700), (top / "runner", 0o700),
                           (top / "runner/qrexec_policy.py", 0o700), (top / "runner/disks.py", 0o600),
                           (top / "build/programs/qubesdb-daemon", 0o744)):
            path.chmod(mode)
            with self.subTest(path):
                said = self.call("start", "work", works=False, top=top)
                self.assertIn(str(path), said)
                subprocess.run(["bash", "-ec", said.partition("try again: ")[2]], check=True)
                self.call("start", "work", top=top)  # the advice helps
        for name in "programs/initrd", "programs/qubes-guid", "template/done":
            (top / "build" / name).unlink()
            with self.subTest(name):
                self.assertIn(f"Run make in {top}", self.call("start", "work", works=False, top=top))
            (top / "build" / name).touch()

    def test_run_and_terminal(self):
        top = self.checkout()
        self.call("create", "work", "--disk", "256M")
        for command in ("run", "work", "true"), ("terminal", "work"):
            with self.start(*command, top=top) as process:
                self.assertIn("anyqube start work", process.communicate(timeout=30)[0])
            self.assertEqual(process.returncode, 125)
        with self.running("work"):
            for words in (["ls", "-l", "a b"], ["--help"], ["ls", "--", "--"],
                          ["-x", "--", "$HOME", "it's", "", "a\nb"]):
                with self.subTest(words):
                    got = json.loads(self.call("run", "work", *words, top=top))
                    self.assertEqual(got[8:13], ["work", "", "./bin/anyqube", "command.py", "--"])
                    self.assertEqual((got[13], shlex.split(got[14])), ("work", words))
            self.assertEqual(json.loads(self.call("run", "work", "--", "ls", top=top))[14:], ["ls"])
            got = json.loads(self.call("run", "work", "--", "--", "ls", top=top))
            self.assertEqual(got[14:], ["-- ls"])  # only the first belongs to us
            self.assertIn("needs a command", self.call("run", "work", works=False, top=top))
            got = json.loads(self.call("terminal", "work", top=top))
            self.assertEqual(got[11:], ["command.py", "--terminal", "work"])

    def test_refuses_root(self):
        code = ("import os, runpy, sys; os.geteuid = lambda: 0; sys.argv = sys.argv[1:]; "
                "runpy.run_path(sys.argv[0], run_name='__main__')")
        for arguments in ("create", "work"), ("list",), ("delete", "work"), ("start", "work"), \
                ("run", "work", "ls"), ("terminal", "work"):
            with self.subTest(arguments):
                done = subprocess.run(
                    [sys.executable, "-c", code, TOP / "bin/anyqube", *arguments], text=True,
                    env={**os.environ, "HOME": str(self.home)}, capture_output=True, check=False,
                    stdin=subprocess.DEVNULL)
                self.assertEqual(done.returncode, 125 if arguments[0] in ("run", "terminal") else 1)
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
