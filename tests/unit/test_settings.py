# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import shutil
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

    def test_missing_setting_stops_fedora(self):
        good = run.qube_settings("a", "Area/City")
        commands, zones, console = (self.folder / name for name in ("bin", "zones", "console"))
        (zones / "Area").mkdir(parents=True)
        (zones / "Area/City").touch()
        commands.mkdir()
        for name, text in (("systemctl", "exit 0"), ("dmesg", "exit 0"),
                           ("qubesdb-read", f'cat "{self.folder}/db$1"')):
            (commands / name).write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
            (commands / name).chmod(0o755)
        script = (ROOT / "template/files/etc/anyqube-settings.sh").read_text(encoding="utf-8")
        # By their full paths: this computer may have real ones, and bash can change PATH.
        for real, ours in (("/dev/console", console), ("/usr/share/zoneinfo", zones),
                           *((name, commands / name) for name in (
                               "systemctl", "dmesg", "qubesdb-read"))):
            self.assertIn(real, script)
            script = script.replace(real, str(ours))

        def start(settings):
            console.write_text("", encoding="utf-8")
            shutil.rmtree(self.folder / "db", ignore_errors=True)
            for key, value in settings.items():
                file = self.folder / f"db{key}"
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(value, encoding="utf-8")
            code = subprocess.run(["bash", "--norc", "-c", script], timeout=10, check=False,
                                  stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
            return code, console.read_text(encoding="utf-8")

        self.assertEqual(start(good), (0, ""))
        for key in good:
            for bad in {k: v for k, v in good.items() if k != key}, {**good, key: ""}:
                with self.subTest(key, empty=key in bad):
                    code, said = start(bad)
                    self.assertEqual(code, 1)
                    self.assertIn(f"ANYQUBE-INIT FAIL the setting {key} is missing.", said)
        code, said = start({**good, "/qubes-timezone": "Mars/Base"})
        self.assertEqual(code, 1)
        self.assertIn("FAIL Fedora does not know the time zone of the host.", said)
