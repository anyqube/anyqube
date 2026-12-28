# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class MakeHelpTest(unittest.TestCase):
    def test_help_lists_targets(self):
        out = subprocess.run(["make", "-s", "help"], cwd=ROOT, check=True,
                             capture_output=True, text=True).stdout
        for target in ("help", "test", "test-vm", "clean"):
            self.assertRegex(out, r"(?m)^%s\t" % target)


if __name__ == "__main__":
    unittest.main()
