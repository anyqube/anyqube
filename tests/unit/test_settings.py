# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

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
            "/qubes-vm-persistence": "rw-only", "/qubes-vm-updateable": "False",
            "/qubes-service/meminfo-writer": "0", "/qubes-service/qubes-update-check": "0",
            "/qubes-gui-enabled": "False"})
        windows = run.qube_settings("a", "Area/City", "de+nodeadkeys")
        windows.pop("/qubes-random-seed")
        self.assertEqual(windows, {
            **one, "/qubes-gui-enabled": "True", "/default-user": "user",
            "/qubes-gui-domain-xid": "0", "/keyboard-layout": "de+nodeadkeys"})

    def test_keyboard_of_the_host(self):
        file = self.folder / "keyboard"
        for text, layout in (
                ('# a comment\nXKBMODEL="pc105"\nXKBLAYOUT="de"\nXKBVARIANT=""\n', "de"),
                ("XKBLAYOUT=us\nXKBVARIANT=intl\nXKBOPTIONS=\n", "us+intl"),
                ("XKBLAYOUT='us,de'\nXKBVARIANT=',nodeadkeys'\n", "us,de+,nodeadkeys"),
                ("XKBLAYOUT=us\nXKBOPTIONS=grp:alt_shift_toggle,ctrl:nocaps\n",
                 "us++grp:alt_shift_toggle,ctrl:nocaps")):
            file.write_text(text, encoding="utf-8")
            with self.subTest(text), mock.patch("qemu.say") as say:
                self.assertEqual(run.host_keyboard(file), layout)
                say.assert_not_called()
        for bad in (b"", b"XKBLAYOUT=\n", b'XKBLAYOUT="de', b"XKBLAYOUT=-display\n", b"\xff",
                    b"XKBLAYOUT=de\nXKBVARIANT=-option\n",
                    b"XKBLAYOUT=de\nXKBOPTIONS=-display\n", b"XKBLAYOUT='de us'\n",
                    b"XKBLAYOUT='de\nus'\n", b"XKBLAYOUT=de+x\n", b"XKBLAYOUT='*'\n",
                    b"XKBLAYOUT=" + b"d" * 201, None):
            file.unlink() if bad is None else file.write_bytes(bad)
            with self.subTest(bad), mock.patch("qemu.say") as say:
                self.assertEqual(run.host_keyboard(file), "us")
                self.assertRegex(say.call_args[0][0], "cannot use the keyboard .* American one$")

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
        commands, zones, console, symbols = (
            self.folder / name for name in ("bin", "zones", "console", "symbols"))
        symbols.mkdir()
        for name in "us", "de":
            (symbols / name).write_text(f'xkb_symbols "{name}-x" {{\n', encoding="utf-8")
        (zones / "Area").mkdir(parents=True)
        (zones / "Area/City").touch()
        commands.mkdir()
        for name, text in (("systemctl", "exit 0"), ("dmesg", "exit 0"),
                           ("qubesdb-read", f'cat "{self.folder}/db$1"'),
                           ("qubesdb-write", f'echo "$2" > "{self.folder}/db$1"')):
            (commands / name).write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8")
            (commands / name).chmod(0o755)
        script = (ROOT / "template/files/etc/anyqube-settings.sh").read_text(encoding="utf-8")
        # By their full paths: this computer may have real ones, and bash can change PATH.
        for real, ours in (("/dev/console", console), ("/usr/share/zoneinfo", zones),
                           ("/usr/share/X11/xkb/symbols", symbols),
                           *((name, commands / name) for name in (
                               "systemctl", "dmesg", "qubesdb-read", "qubesdb-write"))):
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

        def keyboard(layout):
            """What Fedora says, and the layout that it then uses."""
            code, said = start({**good, "/keyboard-layout": layout})
            self.assertEqual(code, 0)  # never a reason to stop
            return said, (self.folder / "db/keyboard-layout").read_text(encoding="utf-8").strip()
        for layout in "de", "de+de-x", "us,de+,de-x", "us++ctrl:nocaps", "us,de+us-x":
            with self.subTest(layout):
                self.assertEqual(keyboard(layout), ("", layout))
        for layout in "xx", "de+us-x", "us,xx", "us,de+,us-x", "de+de", "xx++ctrl:nocaps", \
                "xx++" + "x" * 196:
            with self.subTest(layout):
                self.assertEqual(keyboard(layout), (
                    "\nANYQUBE-INIT NOTE The qube uses the American keyboard layout. "
                    f"Fedora does not know this one: {layout}\n", "us"))
