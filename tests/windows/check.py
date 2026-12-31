# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks every pixel of a virtual screen on which qubes-guid shows the windows of a pretended
qube. Started by run.sh."""
import os
import socket
import struct
import subprocess
import time

from Xlib import X, display, error

from qube import BORDER, CID, COLOUR, CONFIGURE, NAME, PICTURE, SEEN, Gone, Qube

DISPLAY, WIDTH, HEIGHT = ":5", 1280, 800
GUID, XSERVER = 0x70040000 + CID, 0x70050000 + CID  # users that nobody else has
WHITE = b"\xff\xff\xff\0"


def ok(what):
    print(f"ok: {what}")


def cookie_file(path, cookie, owner):
    """A file like that of xauth, which only the owner can read."""
    fields = socket.gethostname().encode(), DISPLAY[1:].encode(), b"MIT-MAGIC-COOKIE-1", cookie
    with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o400), "wb") as file:
        file.write(struct.pack(">H", 256) + b"".join(
            struct.pack(">H", len(field)) + field for field in fields))
        os.fchown(file.fileno(), owner, owner)
    return path


class Screen:
    """An X server that lets in only who has the cookie, and another program that uses it."""
    def __init__(self):
        cookie = os.urandom(16)
        self.guid_cookie = cookie_file("/run/guid-cookie", cookie, GUID)
        os.environ["XAUTHORITY"] = cookie_file("/run/own-cookie", cookie, 0)
        self.server = subprocess.Popen(
            ["Xvfb", DISPLAY, "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-br", "-s", "0", "-noreset",
             "-nolisten", "tcp", "-extension", "GLX",
             "-auth", cookie_file("/run/server-cookie", cookie, XSERVER)],
            user=XSERVER, group=XSERVER, extra_groups=[], stdin=subprocess.DEVNULL)
        end = time.monotonic() + 20
        while True:
            try:
                self.display = display.Display(DISPLAY)
                break
            except (error.DisplayError, OSError):
                assert self.server.poll() is None and time.monotonic() < end, "no X server"
                time.sleep(0.1)
        self.root = self.display.screen().root

    def qube(self, **options):
        return Qube(DISPLAY, GUID, self.guid_cookie, **options)

    def pixels(self):
        """Blue, green and red of the whole screen. The fourth byte has no meaning."""
        data = self.root.get_image(0, 0, WIDTH, HEIGHT, X.ZPixmap, 0xffffffff).data
        return data[0::4], data[1::4], data[2::4]

    def property(self, window, name):
        found = window.get_full_property(self.display.intern_atom(name), X.AnyPropertyType)
        return found and found.value

    def find(self, number):
        """The window on the screen for a window of the qube."""
        for window in self.root.query_tree().children:
            found = self.property(window, "_QUBES_VMWINDOWID")
            if found and found[0] == number:
                return window
        raise AssertionError(f"window {number} is not on the screen")

    def check_title(self, window, title):
        for name in "WM_NAME", "_NET_WM_NAME":
            found = self.property(self.find(window.number), name)
            if found is None and name == "_NET_WM_NAME" and title == f"[{NAME}]":
                continue  # set only when the qube sends a title
            found = found.decode() if isinstance(found, bytes) else found
            assert found == title, f"{name} is {found!r}, not {title!r}"

    def check(self, qube, what, sizes=None):
        """Every pixel must be right, and stay so. sizes: of windows that are not as large as
        their picture."""
        wanted = bytearray(WIDTH * HEIGHT * 4)
        for window in qube.windows.values():
            draw(wanted, window, *(sizes or {}).get(window.number, (window.width, window.height)))
        wanted = wanted[0::4], wanted[1::4], wanted[2::4]
        end = time.monotonic() + 10
        while (seen := self.pixels()) != wanted and time.monotonic() < end:
            if qube.vchan:
                qube.messages(0.05)
        if seen == wanted:
            time.sleep(0.3)
            seen = self.pixels()
        if seen != wanted:
            wrong = [at for at in range(WIDTH * HEIGHT)
                     if any(a[at] != b[at] for a, b in zip(seen, wanted))]
            raise AssertionError(f"{what}: {len(wrong)} wrong pixels, the first at "
                                 f"{wrong[0] % WIDTH},{wrong[0] // WIDTH}; {qube.guid_said()}")
        if what:
            ok(f"{what}, every pixel of the screen")


def draw(screen, window, width, height):
    """What must be on the screen: the border, the picture inside it, and white where the window
    is larger than its picture."""
    border = struct.pack("<I", COLOUR)
    for y in range(height):
        if BORDER <= y < height - BORDER:
            picture = b""
            if y < window.height:
                picture = window.picture[y * window.width * 4:(y + 1) * window.width * 4]
            line = (picture + WHITE * width)[:width * 4]
            line = border * BORDER + line[BORDER * 4:(width - BORDER) * 4] + border * BORDER
            line = line[:width * 4]  # a window can be narrower than its two borders
        else:
            line = border * width
        at = ((window.y + y) * WIDTH + window.x) * 4
        screen[at:at + width * 4] = line


def pictures(screen):
    qube = screen.qube().connect()
    assert qube.screen == [WIDTH, HEIGHT], qube.screen
    normal = qube.open(60, 50, 300, 200, "hello")
    menu = qube.open(500, 300, 161, 123, "menu", menu=True)
    titles = {normal: f"[{NAME}] hello", menu: f"[{NAME}] menu"}

    def titles_right():
        for window, title in titles.items():
            screen.check_title(window, title)
    screen.check(qube, "a normal window and a menu")
    titles_right()

    # The memory also changes in another place. The qube does not say so, and it must not show.
    for window in normal, menu:
        elsewhere = window.first * 4096 + 2 * 2**20 + (100 * window.width + 100) * 4
        before = qube.memory[elsewhere:elsewhere + 4]
        qube.memory[elsewhere:elsewhere + 4] = bytes(255 - byte for byte in before)
        qube.change(window, 40, 30, 57, 33, os.urandom(57 * 33 * 4))
        screen.check(qube, "only the changed part of a window changes")
        qube.memory[elsewhere:elsewhere + 4] = before
    qube.change(normal, 0, 0, 20, 10, os.urandom(20 * 10 * 4))
    screen.check(qube, "a change under the border leaves the border")

    for window, width, height in (normal, 411, 157), (menu, 90, 201):
        qube.configure(window, window.x, window.y, width, height)
        qube.draw(window, width, height, os.urandom(width * height * 4))
        screen.check(qube, "the qube resizes a window")
        titles_right()

    for window, width, height in (normal, 350, 233), (menu, 222, 210):
        qube.received.clear()
        screen.find(window.number).configure(width=width, height=height)
        screen.display.sync()
        screen.check(qube, "the user resizes a window, and the qube has not answered yet",
                     {window.number: (width, height)})
        wanted = struct.pack("<2i2I", window.x, window.y, width, height)
        qube.wait(lambda: any(kind == CONFIGURE and number == window.number and
                              content[:16] == wanted
                              for kind, number, content in qube.messages()))
        qube.configure(window, window.x, window.y, width, height)
        qube.draw(window, width, height, os.urandom(width * height * 4))
        screen.check(qube, "the qube has answered")
        titles_right()
    ok("titles start with the name of the qube, also after resizing")

    titles[qube.open(800, 50, 64, 48)] = f"[{NAME}]"
    screen.check(qube, "a window for which the qube sends no title")
    titles_right()
    ok("its title is the name of the qube")

    qube.received.clear()
    qube.draw(normal, normal.width, normal.height, normal.picture)
    qube.wait(lambda: (SEEN, normal.number, b"") in qube.messages())
    ok(f"qubes-guid answers each new picture (message {PICTURE})")

    qube.leave()
    assert qube.guid.wait(15) == 0, qube.guid_said()
    qube.windows.clear()
    screen.check(qube, "the qube goes away and its windows close")
    assert not [name for name in os.listdir("/run/qubes") if "running" in name]
    ok("qubes-guid ended with 0")
    qube.stop()


def small_windows(screen):
    """Windows too small for the border show only border. The last size has one pixel of picture."""
    sizes = (1, 1), (6, 6), (8, 8), (8, 100), (100, 8), (9, 9)
    qube = screen.qube().connect()
    for row, menu in enumerate((False, True)):
        for at, (width, height) in enumerate(sizes):
            qube.open(50 + at * 150, 50 + row * 150, width, height, menu=menu,
                      picture=b"\xff\xff\xff\0" * (width * height))
    screen.check(qube, "windows and menus too small for the border show only border")
    qube.stop()
    qube.windows.clear()
    screen.check(qube, None)


def without_cookie(screen):
    qube = Qube(DISPLAY, GUID, "/nonexistent")
    assert qube.guid.wait(15) != 0 and "XOpenDisplay" in qube.guid_said(), qube.guid_said()
    qube.stop()
    ok("the user of qubes-guid cannot use the X server without its cookie")


def prepare():
    os.mkdir("/run/qubes", 0o700)
    os.chown("/run/qubes", GUID, GUID)
    return Screen()


def main():
    screen = prepare()
    try:
        without_cookie(screen)
        pictures(screen)
        small_windows(screen)
        assert screen.server.poll() is None
        screen.display.sync()
        ok("the X server still runs")
    except Gone as gone:
        raise SystemExit(f"FAIL: {gone}") from gone
    finally:
        screen.server.terminate()


if __name__ == "__main__":
    main()
