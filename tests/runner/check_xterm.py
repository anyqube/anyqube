# SPDX-License-Identifier: GPL-2.0-or-later
"""Uses xterm of two real Fedora qubes in its window on a virtual screen: types in it, resizes it
and closes it. Called by check_disks.py."""
import os
import pathlib
import struct
import subprocess
import time

import check_guid

# Where the American keyboard has y, z and '. The German one has z, y and ä there.
KEYS, ENTER = (29, 52, 48), 36
# These are at the same place on both.
SAME = dict(zip("abcdefhiklmnorstu ", (38, 56, 54, 40, 26, 41, 43, 31, 45, 46, 58, 57, 32, 27, 39,
                                       28, 30, 65)))
READ = ("tty > terminal; echo This is Fedora in a window; read -r x; echo \"$x\" > typed; "
        "exec bash --norc")
# Draws the whole window again at each new size, with a black mark in the last column and row. xterm
# 406 of the template loses text that a smaller window covered, so old text would prove nothing.
FILL = r"""draw() {
    read -r rows columns < <(stty size)
    printf '\e[?25l\e[H\e[2J' # without the cursor
    for ((i = 1; i < rows; i++)); do printf "%0$((columns - 1))d\e[7m \e[m\r\n" "$i"; done
    printf "\e[7m%${columns}s\e[m" ''
}
trap draw WINCH
draw
while :; do sleep 0.1; done
"""
CELL, LEFT, MARGIN = (6, 13), 17, 2  # the size of a letter, and the free space around the text; the
# one at the left has the scroll bar
WHITE, BLACK, BORDER = 0xffffff, 0, 4
COLOURS = {"a": 0xcc0000, "b": 0x3465a4}
TEXT = 100  # black pixels right of the scroll bar; the cursor alone has at most 78
UNKNOWN = ("The qube uses the American keyboard layout. "
           "Fedora does not know this one: klingon+qwertz")


def black(rows):
    """The number of black pixels, without the scroll bar."""
    return sum(row[LEFT:].count(BLACK) for row in rows)


def name_of(window, atom, gone):
    """The name of this window, or None if it has none or closes just now."""
    try:
        text = window.get_full_property(atom, 0)  # 0: of any type
    except gone:
        return None
    text = text.value if text else None
    return text.decode(errors="replace") if isinstance(text, bytes) else text


def faults(name, colour, title, rows):
    """What is wrong with this window of the qube. rows are the pixels, with the border."""
    found = []
    if title != f"[{name}] hello":
        found.append(f"the name is {title!r}")
    edge = {*sum(rows[:BORDER] + rows[-BORDER:], []),
            *(p for row in rows for p in row[:BORDER] + row[-BORDER:])}
    if edge != {colour}:
        found.append(f"the border has the colours {[f'{p:06x}' for p in sorted(edge)[:5]]}")
    inside = [row[2 * BORDER:-2 * BORDER] for row in rows[2 * BORDER:-2 * BORDER]]
    if sum(row.count(WHITE) for row in inside) <= sum(map(len, inside)) // 2:
        found.append("the background is not white")
    if black([row[:-2 * BORDER] for row in rows[2 * BORDER:-2 * BORDER]]) < TEXT:
        found.append("there is no text")
    if others := {p for row in inside for p in row} - {WHITE, BLACK}:  # grey is not drawn yet
        found.append(f"inside are the colours {[f'{p:06x}' for p in sorted(others)[:5]]}")
    return found


def missing(rows):
    """What the window lacks of what FILL draws, up to the border."""
    width, height = CELL
    if len(rows) < 2 * height or (len(rows) - 2 * MARGIN) % height or (
            len(rows[0]) - LEFT - MARGIN) % width:
        return ["the size does not fit the letters"]
    found = []
    right, bottom = len(rows[0]) - MARGIN - width, len(rows) - MARGIN - height
    if any(p != BLACK for row in rows[BORDER:-BORDER] for p in row[right:-BORDER]):
        found.append("the mark in the last column")
    if any(p != BLACK for row in rows[bottom:-BORDER] for p in row[LEFT:-BORDER]):
        found.append("the mark in the last row")
    for line, y in enumerate(range(MARGIN, bottom, height), 1):
        # The border covers the top of the first line.
        cells = [{p for row in rows[max(y, BORDER):y + height] for p in row[x:x + width]}
                 for x in range(LEFT, right, width)]
        if lacking := sum(cell != {WHITE, BLACK} for cell in cells):
            found.append(f"{lacking} letters in line {line}")
    return found


def run(base):  # pylint: disable=too-many-locals,too-many-statements
    from Xlib import error, X  # pylint: disable=import-outside-toplevel
    from Xlib.protocol import event  # pylint: disable=import-outside-toplevel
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

    def title(found):
        return name_of(found, screen.intern_atom("WM_NAME"), error.BadWindow)

    def window(name):
        for found in root.query_tree().children:
            if title(found) == f"[{name}] hello":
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

    def picture(name):
        """The rows of pixels where this window is on the screen."""
        if not (found := window(name)):
            return []
        place = found.get_geometry()
        data = root.get_image(place.x, place.y, place.width, place.height, X.ZPixmap,
                              0xffffffff).data
        pixels = [value & 0xffffff for (value,) in struct.iter_unpack("<I", data)]
        return [pixels[at:at + place.width] for at in range(0, len(pixels), place.width)]

    def wrong(name):
        found = window(name)
        return faults(name, COLOURS[name], found and title(found), picture(name))

    def looks_right(name, what):
        wait_for(lambda: not wrong(name), 60)
        check(f"{name}: {what}: {wrong(name) or 'nothing is wrong'}", not wrong(name))

    def steady(name):
        """The picture, when it has stayed the same for half a second."""
        def same():
            before = picture(name)
            time.sleep(0.5)
            return before if before == picture(name) else None
        found = wait_for(same, 20)
        check(f"{name}: the picture is steady", found)
        return found

    def focus(name):
        window(name).set_input_focus(X.RevertToParent, X.CurrentTime)
        screen.sync()

    def type_keys(keys):
        for key in *keys, ENTER:
            xtest.fake_input(screen, X.KeyPress, key)
            xtest.fake_input(screen, X.KeyRelease, key)
        screen.sync()

    def type_text(text):
        type_keys([SAME[letter] for letter in text])

    def has(name, file):
        return command(name, f"test -e {file}")[0] == 0

    def types_a_command(name, other, file):
        focus(name)
        before, untouched = steady(name), steady(other)
        type_text(f"touch {file}")
        check(f"{name}: a command typed into its window writes a file", wait_for(
            lambda: has(name, file), 20))
        check("  and its picture has more text", wait_for(
            lambda: black(picture(name)) > black(before) + TEXT, 10))
        check(f"  and nothing changes in the window of {other}", steady(other) == untouched)

    def resize(name):
        """Makes the window smaller, as large as before, and larger."""
        def size():
            return [int(n) for n in command(name, "stty size < $(cat terminal)")[1].split()]

        def complete(what):
            wait_for(lambda: not missing(picture(name)) and not wrong(name), 20)
            rows = steady(name)
            lacks = missing(rows) + faults(name, COLOURS[name], title(window(name)), rows)
            check(f"{name}: {what} has all its text and both marks: "
                  f"{'; '.join(lacks[:5]) or 'nothing is missing'}", not lacks)
            return rows

        check("the program that draws comes into the qube", command(
            name, "cat > fill", data=FILL.encode())[0] == 0)
        focus(name)
        type_text("bash fill")
        full = complete("the full window")
        lines, columns = size()
        for what, more_columns, more_lines in (("the smaller window", -25, -8), (
                "the window as large as before", 0, 0), ("the larger window", 10, 8)):
            width = len(full[0]) + more_columns * CELL[0]
            height = len(full) + more_lines * CELL[1]
            window(name).configure(width=width, height=height)
            screen.sync()
            wanted = [lines + more_lines, columns + more_columns]
            check(f"{name}: Fedora gets the new size {wanted}", wait_for(
                lambda wanted=wanted: size() == wanted, 20))
            rows = complete(what)
            check(f"  and has {width}x{height} pixels",
                  (len(rows[0]), len(rows)) == (width, height))
            if not more_lines:
                check("  and its picture is the same as before", rows == full)

    def close(name, other, client):
        """Asks the window to close, as a desktop does."""
        def xterm(qube):  # 0 if it runs, 1 if not. The template has no pgrep
            return command(qube, "cat /proc/[0-9]*/comm 2>/dev/null | grep -qx xterm")[0]

        found = window(name)
        delete = screen.intern_atom("WM_DELETE_WINDOW")
        check(f"{name}: its window can be asked to close", delete in found.get_wm_protocols())
        check("  and xterm runs", xterm(name) == 0)
        found.send_event(event.ClientMessage(
            window=found, client_type=screen.intern_atom("WM_PROTOCOLS"),
            data=(32, [delete, X.CurrentTime, 0, 0, 0])))
        screen.sync()
        check("  and then xterm ends", wait_for(lambda: client.poll() is not None, 20)
              and xterm(name) == 1)
        check("  and its window is gone", wait_for(lambda: not window(name), 10))
        check(f"  and xterm of {other} runs on", xterm(other) == 0)
        looks_right(other, "its window stays")

    clients = [subprocess.Popen(["runner/command.py", name,
                                 f"xterm -T hello -geometry 70x20 -e '{READ}'"])
               for name in "ab"]
    check("both windows open", wait_for(lambda: all([placed("a", 10), placed("b", 510)]), 60))
    for name in "ab":
        looks_right(name, "xterm has the border and the name of its qube, and text")
    for name, wanted in ("a", "zyä\n"), ("b", "yz'\n"):
        focus(name)
        type_keys(KEYS)
        wait_for(lambda name=name: command(name, "test -s typed")[0] == 0, 20)
        found = command(name, "cat typed")[1].decode(errors="replace")
        check(f"{name}: the keys type {found!r}", found == wanted)
    check("b: the owner sees why its keyboard is American", f"the VM says: {UNKNOWN}" in b.said())
    check("a: and a layout that Fedora knows is no news", "keyboard" not in a.said())

    began = time.monotonic()
    types_a_command("a", "b", "made")
    types_a_command("b", "a", "found")
    check("each file is only in the qube of its window", not has("a", "found")
          and not has("b", "made") and has("a", "made") and has("b", "found"))
    resize("a")
    close("a", "b", clients[0])

    # Fedora would ask at the start of its session, and again every 5 seconds.
    time.sleep(max(0, began + 6 - time.monotonic()))
    for qube in a, b:
        check(f"{qube.name}: Fedora does not ask for icons", "Icon" not in qube.said())
        qube.runner.terminate()
        qube.ends("SIGTERM", 0, "stopping")
    for client in clients:
        client.wait(30)
    check("the windows are gone", not window("a") and not window("b") and not check_guid.guids())
