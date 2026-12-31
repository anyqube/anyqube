# SPDX-License-Identifier: GPL-2.0-or-later
"""Opens xterm of two real Fedora qubes on a virtual screen and types in it. Called by
check_disks.py."""
import os
import pathlib
import struct
import subprocess
import time

import check_guid

# Where the American keyboard has y, z and '. The German one has z, y and ä there.
KEYS, ENTER = (29, 52, 48), 36
READ = "read -r x; echo \"$x\" > typed; exec sleep 1000"
UNKNOWN = ("The qube uses the American keyboard layout. "
           "Fedora does not know this one: klingon+qwertz")


def run(base):
    from Xlib import X  # pylint: disable=import-outside-toplevel
    from Xlib.ext import xtest  # pylint: disable=import-outside-toplevel
    check, wait_for, command = base.check, base.wait_for, base.command
    base.use_template()
    base.own_etc()
    os.environ["DISPLAY"] = check_guid.DISPLAY
    screen, _ = check_guid.start_screen(base)
    root = screen.screen().root

    def start(name, label, keyboard):
        pathlib.Path("/etc/default/keyboard").write_text(keyboard, encoding="utf-8")
        qube = base.Qube(name, private=base.new_private(name, "256M"), windows=True, label=label)
        check(f"{name}: qubes-guid starts", wait_for(lambda: name in check_guid.guids(), 20))
        return qube

    began = time.monotonic()
    a = start("a", "red", 'XKBMODEL="pc105"\nXKBLAYOUT="de"\nXKBVARIANT=""\nXKBOPTIONS=""\n')
    b = start("b", "blue", "XKBLAYOUT=klingon\nXKBVARIANT=qwertz\n")

    def connected(name):
        """qubes-guid removes this file when the window program of the qube has answered."""
        folder = pathlib.Path(f"/proc/{check_guid.guids()[name]}/root/run/qubes")
        return not list(folder.glob("guid-booting.*")) and (folder / "appviewer.lock").exists()
    for name in "ab":
        check(f"{name}: the window program of Fedora answers", wait_for(
            lambda name=name: connected(name), 280))
        print(f"{name}: after {time.monotonic() - began:.0f} s", flush=True)
    for name in "ab":
        check(f"{name}: the session of Fedora is ready", wait_for(lambda name=name: command(
            name, "test -S /run/qubes/qrexec-server.user.sock")[0] == 0, 60))
        print(f"{name}: after {time.monotonic() - began:.0f} s", flush=True)

    def window(name):
        for found in root.query_tree().children:
            title = found.get_full_property(screen.intern_atom("WM_NAME"), X.AnyPropertyType)
            if title and title.value in (f"[{name}] hello", f"[{name}] hello".encode()):
                return found
        return None

    def placed(name, x):
        """Moves the window there. No window manager does it here, and a window can come at 0, 0
        whatever its program asked for, and cover the other. xterm starts with 1 pixel: a move
        before it has its size would make qubes-guid keep the old one."""
        if not (found := window(name)) or (place := found.get_geometry()).width < 100:
            return False
        if (place.x, place.y) == (x, 20):
            return True
        found.configure(x=x, y=20)
        return False

    def drawn(name, border):
        """Whether the window has this border, 4 pixels wide, and xterm in it."""
        if not (found := window(name)):
            return False
        place = found.get_geometry()
        data = root.get_image(place.x, place.y, place.width, place.height, X.ZPixmap,
                              0xffffffff).data
        pixels = [value & 0xffffff for (value,) in struct.iter_unpack("<I", data)]
        rows = [pixels[at:at + place.width] for at in range(0, len(pixels), place.width)]
        edge = {*sum(rows[:4] + rows[-4:], []), *(p for row in rows for p in row[:4] + row[-4:])}
        inside = [p for row in rows[8:-8] for p in row[8:-8]]
        return edge == {border} and inside.count(0xffffff) > len(inside) // 2

    clients = [subprocess.Popen(["runner/command.py", name,
                                 f"xterm -T hello -geometry 70x20 -e '{READ}'"])
               for name in "ab"]
    check("both windows open", wait_for(lambda: all([placed("a", 10), placed("b", 510)]), 60))
    for name, border in ("a", 0xcc0000), ("b", 0x3465a4):
        check(f"{name}: xterm has the border and the name of its qube", wait_for(
            lambda name=name, border=border: drawn(name, border), 60))
    for name, wanted in ("a", "zyä\n"), ("b", "yz'\n"):
        window(name).set_input_focus(X.RevertToParent, X.CurrentTime)
        for key in *KEYS, ENTER:
            xtest.fake_input(screen, X.KeyPress, key)
            xtest.fake_input(screen, X.KeyRelease, key)
        screen.sync()
        wait_for(lambda name=name: command(name, "test -s typed")[0] == 0, 20)
        found = command(name, "cat typed")[1].decode(errors="replace")
        check(f"{name}: the keys type {found!r}", found == wanted)
    check("b: the owner sees why its keyboard is American", f"the VM says: {UNKNOWN}" in b.said())
    check("a: and a layout that Fedora knows is no news", "keyboard" not in a.said())

    # Fedora would ask at the start of its session, and again every 5 seconds.
    time.sleep(6)
    for qube in a, b:
        check(f"{qube.name}: Fedora does not ask for icons", "Icon" not in qube.said())
        qube.runner.terminate()
        qube.ends("SIGTERM", 0, "stopping")
    for client in clients:
        client.wait(30)
    check("the windows are gone", not window("a") and not window("b") and not check_guid.guids())
