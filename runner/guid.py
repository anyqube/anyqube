# SPDX-License-Identifier: GPL-2.0-or-later
"""Shows the windows of a qube on the desktop, through qubes-guid. See docs/design.md."""
import contextlib
import os
import pathlib
import re
import shutil
import stat
import subprocess
import time

import lockdown

LABELS = {"red": 0xcc0000, "orange": 0xf57900, "yellow": 0xedd400, "green": 0x73d216,
          "gray": 0x555753, "blue": 0x3465a4, "purple": 0x75507b, "black": 0x000000}
LAST_CID = 32751  # qubes-guid takes no higher one
WAIT = 300  # seconds for the qube to start its window program; Fedora needed up to 110 in CI
SESSION = 30  # seconds from the answer of the window program to the session of the user
CONFIG = pathlib.Path(__file__).resolve().with_name("guid.conf")
MAX_COOKIES = 65536
LOCAL, ANY = 256, 65535  # which computer a cookie is for


class NoWindows(ValueError):
    """The qube asks for windows and cannot have them. The text says why."""


def advice(name, settings):
    if command := os.environ.get("ANYQUBE_COMMAND"):  # set by bin/anyqube and runner/enter.sh
        return (f"To start it once without windows: {command} start --no-windows {name}. "
                f"In another terminal, {command} terminal {name} then opens its terminal")
    remove = " and remove \"window_memory\"" if "window_memory" in settings else ""
    return (f"To start it without windows, set \"windows\": false in its settings{remove}. "
            f"\"sudo runner/command.py --terminal {name}\" then opens a terminal")


def cookies(path, number):
    """The entries for this display of this computer, from a file like that of xauth."""
    # Without O_NONBLOCK, opening a named pipe waits for a writer.
    with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NONBLOCK)) as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise NoWindows(f"{path} is not a regular file")
        data = file.read(MAX_COOKIES + 1)
    if len(data) > MAX_COOKIES:
        raise NoWindows(f"{path} is larger than {MAX_COOKIES} bytes")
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


def screen():
    """The display and its cookies. An error says why the qube cannot have windows."""
    display = os.environ.get("DISPLAY", "")
    number = re.fullmatch(r":([0-9]{1,5})(\.[0-9]+)?", display)
    if not number:
        raise NoWindows("DISPLAY does not name a screen of this computer, so there is no desktop "
                        "to show its windows on, as in a login over SSH")
    path = os.environ.get("XAUTHORITY")
    if not path:
        raise NoWindows("XAUTHORITY is not set")
    try:
        cookie = cookies(path, number[1].encode())
    except OSError as error:
        raise NoWindows(error) from None
    if not cookie:
        raise NoWindows(f"{path} has no cookie for the screen {display}")
    return display, cookie


def find():
    """The program, the display and its cookies. An error says why the qube cannot have windows."""
    program = shutil.which("qubes-guid")
    if not program:
        raise NoWindows("qubes-guid is not in PATH")
    return program, *screen()


class Windows:
    """The qubes-guid of one qube. The qube runs on if it ends after the windows have worked."""

    def __init__(self, spawn, found, name, label, cid, memory, log):
        """found comes from find(). memory is that of window_memory.create. log is a file."""
        program, display, cookie = found
        fd = os.open(f"/proc/self/fd/{memory.fileno()}", os.O_RDONLY)
        try:
            # Without its settings qubes-guid would go on, with the keys for copy and paste.
            if spawn(["test", "-r", str(CONFIG)], guid_of=cid, cookie=cookie).wait(10):
                raise NoWindows(f"the user of qubes-guid cannot read {CONFIG}")
            self.process = spawn(
                [program, "-f", "-d", str(cid), "-N", name, "-c", hex(LABELS[label]),
                 "-C", str(CONFIG)], (fd,), guid_of=cid, cookie=cookie, umask=0o77,
                stdout=log, stderr=log,  # the qube can cause any number of lines
                env={"PATH": "/usr/bin:/bin", "DISPLAY": display, "XAUTHORITY": lockdown.COOKIE,
                     "ANYQUBE_WINDOWS": str(fd),
                     **{key: os.environ[key] for key in ("LD_LIBRARY_PATH",) if key in os.environ}})
        except (OSError, subprocess.SubprocessError) as error:  # also if it cannot be locked down
            raise NoWindows(f"qubes-guid cannot start: {error}") from None
        finally:
            os.close(fd)
        self.display = display
        self.booting = f"guid-booting.{cid}"
        self.folder = None  # its private directory, which can be read here after its end
        with contextlib.suppress(OSError):  # it has ended already
            self.folder = os.open(f"/proc/{self.process.pid}/root{lockdown.PRIVATE}", os.O_RDONLY)
        self.limit = None
        self.connected, self.told, self.since, self.greeted = False, False, None, False
        self.since_connected = None

    def start_clock(self):
        """From now on the qube has WAIT seconds to connect. A disk check before does not count."""
        if self.limit is None:
            self.limit = time.monotonic() + WAIT

    def look(self):
        """qubes-guid makes the first file when it has the screen, and only then connects to the
        qube. After that it removes the other one, which it made at its start."""
        if self.folder is not None and not self.connected:
            files = os.listdir(self.folder)
            self.connected = "appviewer.lock" in files and self.booting not in files

    def ready(self, session):
        """True once, when programs in the qube can open windows. session: the qube has said that
        its user is logged in. That line can get lost, so SESSION seconds are enough too."""
        if not self.connected or self.greeted or self.process.poll() is not None:
            return False
        self.since_connected = self.since_connected or time.monotonic()
        self.greeted = bool(session) or time.monotonic() - self.since_connected >= SESSION
        return self.greeted

    def close(self):
        """Without this its private directory, with the cookie, would outlive qubes-guid."""
        if self.folder is not None:
            os.close(self.folder)
            self.folder = None

    def news(self):
        """What to tell the owner, once. If connected is False then, the windows have never worked
        and the qube must stop. qubes-guid also ends when QEMU does, and that is no
        news. QEMU's own end follows at once then, so wait a second."""
        if self.told:
            return None
        now = time.monotonic()
        code = self.process.poll()  # before look(), which then sees all that it did
        self.look()
        why = (f"qubes-guid for the screen {self.display} ended with code {code} before it "
               "connected to the qube")
        if os.environ.get("ANYQUBE_COMMAND"):  # its user has no --console
            why += (". Is that the screen that you see? Start the qube from a terminal that you "
                    "opened on your desktop")
        else:
            why += "; its own messages are in the log of --console"
        if code is not None:
            self.close()
            self.since = self.since or now
            if now - self.since < 1:
                return None
        elif self.connected or self.limit is None or now < self.limit:
            return None
        else:
            self.process.kill()
            why = f"no window program in it answered within {WAIT} seconds"
        self.told = True
        if not self.connected:
            return f"its windows do not work: {why}"
        return ("the qube runs on, but its windows are gone, and unsaved work in them may be lost. "
                "A new start of the qube brings windows back")
