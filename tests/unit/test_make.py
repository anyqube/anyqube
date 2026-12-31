# SPDX-License-Identifier: GPL-2.0-or-later
"""What "make" does first, and what it does again after an update. The programs that it calls to
download and build are replaced by small ones, which write down that they ran, and so is the
compiler."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

TOP = pathlib.Path(__file__).parents[2]
MADE = {  # what each of them leaves in build/
    "runner/packages.py": "", "template/fetch.sh": "template/root.img",
    "tests/qubesdb/build.sh": "qubesdb/src/daemon/qubesdb-daemon qubesdb/src/client/qubesdb-cmd "
                              "qubesdb/src/client/libqubesdb.so",
    "tests/qrexec/build.sh": "qrexec/src/daemon/qrexec-daemon qrexec/src/daemon/qrexec-client "
                             "qrexec/src/libqrexec/libqrexec-utils.so.4",
    "tests/windows/build.sh": "windows/qubes-guid windows/libqubes-pure.so.0",
    "template/initramfs.sh": "programs/initrd.new"}


class Make(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = pathlib.Path(folder.name, "checkout")
        shutil.copytree(TOP, self.top, ignore=shutil.ignore_patterns("build", ".git", "video"))
        for program, files in MADE.items():
            self.write(program, "".join(f"install -D /dev/null build/{file}\n"
                                        for file in files.split()))

        (self.top / "cc").write_text('#!/bin/bash\nwhile [ "$1" != -o ]; do shift; done\n: > "$2"\n',
                                     encoding="utf-8")
        (self.top / "cc").chmod(0o755)

    def write(self, program, text):
        (self.top / program).write_text(f"#!/bin/bash -e\necho {program} >> ran\n{text}",
                                        encoding="utf-8")

    def make(self, *options):
        """The exit code, and which of the programs ran."""
        (self.top / "ran").write_text("", encoding="utf-8")
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("MAKELEVEL", "MAKEFLAGS", "MFLAGS", "PACKAGES")}
        done = subprocess.run(["make", "CC=./cc", *options], cwd=self.top, env=clean, check=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.said = done.stdout
        return done.returncode, (self.top / "ran").read_text(encoding="utf-8").split()

    def test_an_update_brings_new_programs(self):
        self.assertEqual(self.make()[0], 0, self.said)
        self.assertEqual(self.make(), (0, []))
        # As if an older Makefile, which did not know this program, had built all of it.
        guid = self.top / "build/programs/qubes-guid"
        guid.unlink()
        for path in self.top.rglob("*"):
            os.utime(path, (10**9, 10**9))
        self.assertEqual(self.make(), (0, []))
        os.utime(self.top / "Makefile")  # the update
        code, ran = self.make()
        self.assertEqual(code, 0, self.said)
        self.assertIn("tests/windows/build.sh", ran)
        self.assertNotIn("template/fetch.sh", ran)  # no second download
        self.assertTrue(guid.exists())

    def test_a_missing_package_stops_it_before_all_else(self):
        self.write("runner/packages.py", "sleep 1; echo 'a package is missing'; exit 1\n")
        for options in (), ("-j8",), ("-j8", "all"):
            with self.subTest(options):
                code, ran = self.make(*options)
                self.assertNotEqual(code, 0)
                self.assertEqual(ran, ["runner/packages.py"])
                self.assertIn("a package is missing", self.said)
                self.assertEqual(list((self.top / "build").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
