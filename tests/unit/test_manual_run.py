# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs tests/manual/01-start-fedora.sh to its end with fakes for sudo, the download, the build
and Fedora. It needs /dev/kvm only to exist. On Qubes OS the script refuses, so these are skipped."""
import os
import pathlib
import pty
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

import test_manual

SCRIPT = "tests/manual/01-start-fedora.sh"
FILES = {
    "runner/run.py": 'def host_zone():\n    return "Asia/Kathmandu"\n',
    "template/fetch.sh": """[ ! -e "$1" ] || exit 0
new=$(mktemp -d "$1.XXXXXX")
trap 'rm -rf "$new"' EXIT
touch "$new/root.img" "$new/vmlinuz" "$new/modules.img"
echo downloading
mv "$new" "$1"
""",
    "template/new-private.sh": 'echo disk > "$1"\n',
    "template/initramfs.sh": 'echo initramfs > "$1"\n',
    "tests/qubesdb/build.sh": "mkdir -p build\n",
    "tests/runner/fedora-files/file": "",
    # In place of the runner: Fedora reports until its input closes.
    "tests/runner/private.sh": """log=$5 kept=${5%/*}/private.img
echo "ANYQUBE-MANUAL start" >> "$log"
new=$(cat /proc/sys/kernel/random/uuid) old=$(cat "$kept")
[ "$old" != disk ] || old=nothing
echo "$new" > "$kept"
printf 'ANYQUBE-SETTINGS my-fedora my-fedora Asia/Kathmandu +0545 active active inactive\r\n' >> "$log"
printf 'ANYQUBE-WORK %s %s\r\n' "$old" "$new" >> "$log"
cat > /dev/null
""",
    "Makefile": "", "vchan-vsock/file": "",
}
STUBS = {"sudo": 'exec "$@"', "dpkg-query": "echo installed", "modprobe": "", "make": "mkdir -p build"}


@unittest.skipIf(test_manual.ON_QUBES or os.getuid() == 0, "it stops earlier here")
@unittest.skipUnless(os.path.exists("/dev/kvm"), "it stops earlier without /dev/kvm")
class Run(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = pathlib.Path(folder.name).resolve()
        self.repo = self.new_copy("repo")
        self.shared = self.repo / "build/manual"
        for name, text in STUBS.items():
            self.stub(name, text)
        self.env = {**os.environ, "PATH": f"{self.dir}/bin:{os.environ['PATH']}"}

    def new_copy(self, name):
        repo = self.dir / name
        shutil.copytree(test_manual.MANUAL, repo / "tests/manual")
        for path, text in FILES.items():
            self.write(repo / path, text if path.endswith(".py") else f"#!/bin/bash\nset -eu\n{text}")
        return repo

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def stub(self, name, text):
        self.write(self.dir / "bin" / name, f"#!/bin/bash\n{text}\n")

    def change(self, path, old, new):
        text = (self.repo / path).read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, f"{old} in {path}")
        self.write(self.repo / path, text.replace(old, new))

    def run_script(self, *arguments, script=None, **env):
        result = subprocess.run(
            [script or self.repo / SCRIPT, *arguments], input="y\n" * 9, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=60, check=False, cwd=self.repo,
            env={**self.env, **env})
        return result.returncode, result.stdout

    def passes(self, **env):
        code, text = self.run_script(**env)
        self.assertEqual(code, 0, text)
        self.assertRegex(text.splitlines()[-1], "^PASS")
        return text

    def fails(self, *arguments, **env):
        code, text = self.run_script(*arguments, **env)
        self.assertNotEqual(code, 0, text)
        self.assertRegex(text, "(?m)^FAIL")
        return text

    def test_pass_twice_and_remove(self):
        self.passes()
        text = self.passes()
        self.assertNotIn("Download it now", text)
        self.assertEqual(self.run_script("--remove")[0], 0)
        self.assertFalse((self.repo / "build").exists())

    def closed_folder(self):
        """Lets the listing of our files also meet a folder that this user may not read."""
        closed = self.dir / "closed"
        closed.mkdir()
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o700)
        self.stub("find", f'[ "$1" != /run ] || set -- "{closed}" "$@"\n'
                          f'exec {shutil.which("find")} "$@"')
        return closed

    def test_a_closed_folder_is_no_error_but_is_named(self):
        closed = self.closed_folder()
        text = self.passes()
        self.assertRegex(text, r"[1-9]\d* folders or files there could not be read")
        self.assertIn(str(closed), (self.shared / "01-start-fedora/not-read.txt").read_text())

    def test_a_new_file_of_ours_is_found(self):
        self.closed_folder()
        seen = self.dir / "seen"
        seen.mkdir()
        find = self.dir / "bin/find"
        self.write(find, find.read_text().replace("set -- ", f'set -- "{seen}" '))
        self.change("tests/runner/private.sh", "log=$5", f"touch {seen}/anyqube-left; log=$5")
        self.assertIn("anyqube-left", self.fails())

    def test_an_unexpected_error_says_where(self):
        self.write(self.repo / "template/initramfs.sh", "#!/bin/bash\nexit 3\n")
        text = self.fails()
        line = re.search(r"unexpected.* line (\d+)", text)
        self.assertTrue(line, text)
        lines = (self.repo / SCRIPT).read_text(encoding="utf-8").splitlines()
        self.assertIn("initramfs.sh", lines[int(line[1]) - 1])

    def test_the_time_for_the_password_does_not_count(self):
        self.change(SCRIPT, "limit=180", "limit=2")
        self.stub("sudo", 'sleep 4; exec "$@"')
        self.passes()

    def test_the_time_limit_holds(self):
        self.change(SCRIPT, "limit=180", "limit=2")
        self.change("tests/runner/private.sh", "ANYQUBE-WORK", "nothing")
        self.assertIn("did not report", self.fails())

    def test_remove_never_touches_another_copy(self):
        other = self.new_copy("other")
        kept = [repo / "build/manual/file" for repo in (self.repo, other)]
        for file in kept:
            self.write(file, "")
        # This cd finds "tests/manual/../.." of the other copy first.
        self.run_script("--remove", script=SCRIPT, CDPATH=str(other))
        self.assertTrue(kept[1].exists())
        self.write(kept[0], "")
        shutil.rmtree(self.repo / "tests/manual")
        (self.repo / "tests/manual").symlink_to(other / "tests/manual")
        self.fails("--remove")
        self.assertEqual([file.exists() for file in kept], [True, True])

    def test_links_in_the_folder_are_not_followed(self):
        outside = self.dir / "outside"
        for name in ("source", "source/build", "01-start-fedora", "template", "tmp",
                     "source/build/x"):
            with self.subTest(name=name):
                shutil.rmtree(self.shared, ignore_errors=True)
                shutil.rmtree(outside, ignore_errors=True)
                self.write(outside / "secret", "secret")
                (outside / "secret").chmod(0o600)
                link = self.shared / name
                link.parent.mkdir(parents=True)
                link.symlink_to(outside)
                self.run_script()
                self.assertEqual([path.name for path in outside.rglob("*")], ["secret"])
                self.assertEqual((outside / "secret").stat().st_mode & 0o777, 0o600)

    def test_hard_links_in_the_folder_are_not_written_to(self):
        file = self.dir / "outside"
        for name in ("01-start-fedora/build.log", "01-start-fedora/start-1.log",
                     "source/build/x"):
            with self.subTest(name=name):
                shutil.rmtree(self.shared, ignore_errors=True)
                self.write(file, "keep")
                file.chmod(0o600)
                (self.shared / name).parent.mkdir(parents=True)
                (self.shared / name).hardlink_to(file)
                self.run_script()
                self.assertEqual((file.read_text(), file.stat().st_mode & 0o777), ("keep", 0o600))

    def in_terminal(self, act):
        """The script is the first program of a terminal. act runs during the download."""
        self.change("template/fetch.sh", "echo downloading\n",
                    f"echo $$ > {self.dir}/pid; echo downloading; sleep 40\n")
        script, master = pty.fork()
        if not script:
            os.execve(self.repo / SCRIPT, [SCRIPT], self.env)
        os.write(master, b"y\n" * 9)
        pid = self.dir / "pid"
        for _ in range(100):
            if pid.exists() and pid.read_text():
                break
            time.sleep(0.1)
        act(master, script)
        for _ in range(80):
            if os.waitpid(script, os.WNOHANG)[0]:
                break
            time.sleep(0.1)
        else:
            os.kill(script, signal.SIGKILL)
            os.waitpid(script, 0)
            self.fail("the script goes on")
        self.assertFalse(pathlib.Path(f"/proc/{int(pid.read_text())}").exists())
        self.assertEqual(list(self.shared.glob("template*")), [])

    def test_a_closed_terminal_ends_the_download(self):
        self.in_terminal(lambda master, script: os.close(master))

    def test_ctrl_c_ends_the_download(self):
        self.in_terminal(lambda master, script: os.write(master, b"\x03"))

    def test_a_part_finished_download_goes_at_the_next_run(self):
        self.write(self.shared / "template.abcdef/kernel.rpm", "")
        self.passes()
        self.assertEqual([path.name for path in self.shared.glob("template*")], ["template"])

    def test_the_texts(self):
        text = self.passes()
        for words in "Ctrl-C", "8 GB", "memory":
            self.assertIn(words, text.split("Download it now?")[0])


if __name__ == "__main__":
    unittest.main()
