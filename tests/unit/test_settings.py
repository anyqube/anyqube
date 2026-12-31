# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "runner"))
import run  # noqa: E402

WAIT = "while [ ! -e /dev/xen/xenbus ]; do\n  sleep 0.1\ndone\n"


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def test_host_zone(self):
        zones, link = self.folder / "zones", self.folder / "localtime"
        (zones / "Area").mkdir(parents=True)
        for name in "Area/City", "Area/bad name", "../outside":
            (zones / name).write_bytes(b"TZif2")
        (zones / "text").write_text("not a zone", encoding="utf-8")

        def zone(target):
            link.unlink(missing_ok=True)
            link.symlink_to(target)
            return run.host_zone(str(link), str(zones))

        self.assertEqual(zone(zones / "Area/City"), "Area/City")
        self.assertEqual(zone("zones/Area/City"), "Area/City")
        for bad in "Mars/Base", "Area", "Area/bad name", "../outside", "text", "":
            with self.subTest(bad), self.assertRaisesRegex(run.Refused, "unknown time zone"):
                zone(zones / bad)
        link.unlink()
        for what in "no file", "a copy instead of a link":
            with self.subTest(what), self.assertRaisesRegex(run.Refused, "unknown time zone"):
                run.host_zone(str(link), str(zones))
            link.write_bytes(b"TZif2")

    def test_settings(self):
        one, two = (run.qube_settings("a", "Area/City") for _ in range(2))
        self.assertNotEqual(one.pop("/qubes-random-seed"), two.pop("/qubes-random-seed"))
        self.assertEqual(one, {
            "/name": "a", "/qubes-timezone": "Area/City", "/qubes-vm-type": "AppVM",
            "/qubes-vm-persistence": "rw-only", "/qubes-service/meminfo-writer": "0",
            "/qubes-gui-enabled": "False"})

    def test_xen_wait(self):
        script, copy = self.folder / "script", self.folder / "copy"
        for text, works in (("echo a\n" + WAIT + "echo b\n", True), ("echo a\n", False),
                            (WAIT + WAIT, False), (WAIT.replace("0.1", "1"), False),
                            (WAIT + WAIT.replace("0.1", "1"), False)):
            script.write_text(text, encoding="utf-8")
            copy.unlink(missing_ok=True)
            done = subprocess.run(
                ["bash", ROOT / "template/files/etc/anyqube-sysinit.sh", script, copy],
                capture_output=True, text=True, timeout=10, check=False)
            with self.subTest(text):
                self.assertEqual((done.returncode, done.stdout),
                                 (0, "a\nb\n") if works else (1, ""))
                self.assertEqual(copy.exists(), works)
