# SPDX-License-Identifier: GPL-2.0-or-later
"""Shows the windows of a qube on the desktop, through qubes-guid. See docs/design.md."""
import os
import pathlib
import re
import shutil
import stat
import time

import lockdown

LABELS = {"red": 0xcc0000, "orange": 0xf57900, "yellow": 0xedd400, "green": 0x73d216,
          "gray": 0x555753, "blue": 0x3465a4, "purple": 0x75507b, "black": 0x000000}
LAST_CID = 32751  # qubes-guid takes no higher one
WAIT = 120  # seconds for the qube to start its window program
CONFIG = pathlib.Path(__file__).resolve().with_name("guid.conf")
MAX_COOKIES = 65536
LOCAL, ANY = 256, 65535  # which computer a cookie is for


def cookies(path, number):
    """The entries for this display of this computer, from a file like that of xauth."""
    # Without O_NONBLOCK, opening a named pipe waits for a writer.
    with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NONBLOCK)) as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError(f"{path} is not a regular file")
        data = file.read(MAX_COOKIES + 1)
    if len(data) > MAX_COOKIES:
        raise ValueError(f"{path} is larger than {MAX_COOKIES} bytes")
    found, at = b"", 0
    while at < len(data):
        start, fields = at, []
        at += 2
        for _ in range(4):  # the computer, the display, the kind and the cookie
            begin = at + 2
            at = begin + int.from_bytes(data[at:begin], "big")
            fields.append(data[begin:at])
        family = int.from_bytes(data[start:start + 2], "big")
        if at <= len(data) and family in (LOCAL, ANY) and fields[1] in (b"", number):
            found += data[start:at]
    return found


def find():
    """The program, the display and its cookies. An error says why there can be no windows."""
    display = os.environ.get("DISPLAY", "")
    number = re.fullmatch(r":([0-9]{1,5})(\.[0-9]+)?", display)
    if not number:
        raise ValueError("DISPLAY does not name a screen of this computer")
    program = shutil.which("qubes-guid")
    if not program:
        raise ValueError("qubes-guid is not in PATH")
    path = os.environ.get("XAUTHORITY")
    if not path:
        raise ValueError("XAUTHORITY is not set")
    cookie = cookies(path, number[1].encode())
    if not cookie:
        raise ValueError(f"{path} has no cookie for the screen {display}")
    return program, display, cookie


class Windows:
    """The qubes-guid of one qube. The qube runs on without it."""

    def __init__(self, spawn, found, name, label, cid, memory, log):
        """found comes from find(). memory is that of window_memory.create. log is a file."""
        program, display, cookie = found
        fd = os.open(f"/proc/self/fd/{memory.fileno()}", os.O_RDONLY)
        try:
            self.process = spawn(
                [program, "-f", "-d", str(cid), "-N", name, "-c", hex(LABELS[label]),
                 "-C", str(CONFIG)], (fd,), guid_of=cid, cookie=cookie, umask=0o77,
                stdout=log, stderr=log,  # the qube can cause any number of lines
                env={"PATH": "/usr/bin:/bin", "DISPLAY": display, "XAUTHORITY": lockdown.COOKIE,
                     "ANYQUBE_WINDOWS": str(fd),
                     **{key: os.environ[key] for key in ("LD_LIBRARY_PATH",) if key in os.environ}})
        finally:
            os.close(fd)
        # qubes-guid makes this file when the qube has answered.
        self.flag = f"/proc/{self.process.pid}/root{lockdown.PRIVATE}/guid-running.{cid}"
        self.limit = time.monotonic() + WAIT
        self.connected, self.told, self.since = False, False, None

    def news(self):
        """What to tell the owner, once. qubes-guid also ends when QEMU does, and that is no
        news. QEMU's own end follows at once then, so wait a second."""
        if self.told:
            return None
        now = time.monotonic()
        self.connected = self.connected or os.path.lexists(self.flag)
        why = "qubes-guid ended"
        if self.process.poll() is not None:
            self.since = self.since or now
            if now - self.since < 1:
                return None
        elif self.connected or now < self.limit:
            return None
        else:
            self.process.kill()
            why = f"no window program in it answered within {WAIT} seconds"
        self.told = True
        if not self.connected:
            return f"the qube runs without windows: {why}"
        return ("the qube runs on, but its windows are gone, and unsaved work in them may be lost. "
                "A new start of the qube brings windows back")
