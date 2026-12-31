# SPDX-License-Identifier: GPL-2.0-or-later
"""Shows windows of a pretended qube on a real desktop, to look at them. Started by run.sh.
qubes-guid runs as the user of the desktop here, so this does not show the separation between
users."""
import os
import struct
import sys

from qube import BORDER, CLOSE, CONFIGURE, Gone, Qube

SQUARE = 24


def picture(width, height):
    """Squares, and at the right and bottom a white and a black line inside the border. A picture
    that is cut off, moved or blurred is easy to see."""
    if width < 2 * BORDER + 4 or height < 2 * BORDER + 4:
        return bytes(width * height * 4)
    rows = {}
    for kind in range(2):
        line = b"".join(struct.pack("<I", 0x3060a0 if (x // SQUARE + kind) % 2 else 0xe0e0c0)
                        for x in range(width))
        rows[kind] = (line[:-4 * (BORDER + 2)] + b"\xff\xff\xff\0" + bytes(4) +
                      line[-4 * BORDER:])
    lines = [rows[y // SQUARE % 2] for y in range(height)]
    lines[-BORDER - 2] = b"\xff\xff\xff\0" * width
    lines[-BORDER - 1] = bytes(4 * width)
    return b"".join(lines)


def main(display, user):
    os.mkdir("/run/qubes", 0o700)
    os.chown("/run/qubes", user, user)
    os.chown("/run/cookie", user, user)
    qube = Qube(display, user, "/run/cookie", memory=512).connect()
    windows = [qube.open(200, 200, 480, 320, "first window", picture=picture(480, 320)),
               qube.open(750, 200, 320, 240, "second window", picture=picture(320, 240))]
    qube.open(200, 600, 240, 120, "menu", menu=True, picture=picture(240, 120))
    print("Close the two normal windows to end this.")
    step = 0
    while windows:
        for kind, number, content in qube.messages(0.5):
            window = qube.windows.get(number)
            if window in windows and kind == CLOSE:
                windows.remove(window)
                qube.close(window)
            elif window and kind == CONFIGURE:
                x, y, width, height = struct.unpack("<2i2I", content[:16])
                qube.configure(window, x, y, width, height)
                if (width, height) != (window.width, window.height):
                    qube.draw(window, width, height, picture(width, height))
        qube.received.clear()
        step += 1
        for window in windows:  # a square that changes its colour
            if window.width > 3 * SQUARE and window.height > 3 * SQUARE:
                colour = struct.pack("<I", 0xff8000 if step % 2 else 0x008040)
                qube.change(window, SQUARE, SQUARE, SQUARE, SQUARE, colour * SQUARE**2)
    qube.leave()
    print("qubes-guid ended with", qube.guid.wait(15))


try:
    main(sys.argv[1], int(sys.argv[2]))
except Gone as gone:
    sys.exit(f"FAIL: {gone}")
