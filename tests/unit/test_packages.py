# SPDX-License-Identifier: GPL-2.0-or-later
"""The packages that the guide in README.md names, and what is said if one is missing."""
import pathlib
import re
import sys
import unittest
from unittest import mock

TOP = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(TOP / "runner"))
import packages  # noqa: E402


class Packages(unittest.TestCase):
    def test_the_guide_names_the_same(self):
        readme = (TOP / "README.md").read_text(encoding="utf-8").replace("\\\n", " ")
        [names] = re.findall(r"^sudo apt install (.+)$", readme, re.M)
        self.assertEqual(sorted(names.split()),
                         sorted({**packages.TO_BUILD, **packages.TO_START}))

    def test_the_lists(self):
        self.assertEqual(set(packages.TO_START), {"qemu-system-x86", "passt", "nftables", "tmux"})
        self.assertEqual(set(packages.TO_BUILD), {
            "make", "gcc", "git", "curl", "cpio", "rpm", "kmod", "e2fsprogs", "pkg-config",
            "libc6-dev", "libsystemd-dev", "libx11-dev", "libx11-xcb-dev", "libxext-dev",
            "libxcb1-dev", "libxcb-shm0-dev", "libxcb-util-dev", "libpng-dev", "libnotify-dev",
            "libconfig-dev"})

    def test_missing(self):
        self.assertIsNone(packages.missing({"bash": "sh", "sbin": "sh"}))
        said = packages.missing({"bash": "sh", "one": "no-such-program", "two": "no/such.h"})
        self.assertIn("missing: one, two.", said)
        self.assertTrue(said.endswith("sudo apt install one two"))

    def test_no_kvm(self):
        with mock.patch.object(packages, "KVM", pathlib.Path("/no/such/device")):
            self.assertIn("virtualization", packages.no_kvm())
        with mock.patch.object(packages, "KVM", pathlib.Path("/dev/null")):
            self.assertIsNone(packages.no_kvm())


if __name__ == "__main__":
    unittest.main()
