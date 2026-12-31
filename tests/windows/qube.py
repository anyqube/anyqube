# SPDX-License-Identifier: GPL-2.0-or-later
"""Plays a qube with windows. It speaks the protocol of the GUI agent of Qubes OS, see
qubes-gui-protocol.h, and the real qubes-guid shows the windows. No VM is started."""
import ctypes
import itertools
import mmap
import os
import select
import struct
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, f"{ROOT}/runner")
import window_memory  # noqa: E402

CID = 77  # qubes-guid takes numbers below 32752
NAME = "fake-qube"
COLOUR = 0xcc0000
BORDER = 2
PAGE = 4096
CREATE, DESTROY, MAP, CONFIGURE, UPDATE, CLOSE, TITLE, PICTURE, SEEN = (
    130, 131, 132, 134, 136, 137, 141, 147, 149)

os.environ["STANDIN_CID"] = str(CID)  # this process is the qube
vchan = ctypes.CDLL(f"{ROOT}/build/libvchan.so", ctypes.RTLD_GLOBAL)
ctypes.CDLL(f"{ROOT}/build/standin.so")
vchan.libvchan_server_init.restype = ctypes.c_void_p
vchan.libvchan_server_init.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_size_t, ctypes.c_size_t]
for call in "read", "write":
    getattr(vchan, f"libvchan_{call}").argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                   ctypes.c_size_t]
for call in "wait", "close", "is_open", "data_ready", "fd_for_select":
    getattr(vchan, f"libvchan_{call}").argtypes = [ctypes.c_void_p]


class Gone(Exception):
    """qubes-guid has ended or does not answer."""


class Window:
    def __init__(self, number, x, y, menu):
        self.number, self.x, self.y, self.menu = number, x, y, menu
        self.width = self.height = self.first = 0
        self.picture = b""


class Qube:
    def __init__(self, display, user, cookie, memory=64, file=None, mode=os.O_RDONLY):
        """user: of qubes-guid. cookie: the file with which it may use the X server.
        file, mode: another window memory, and how qubes-guid gets it."""
        for name in os.listdir("/run/qubes"):  # a killed qubes-guid leaves files
            os.unlink(f"/run/qubes/{name}")
        file = file or window_memory.create(memory, 0)
        self.memory = mmap.mmap(file.fileno(), 0)
        self.free, self.windows, self.input = 0, {}, b""
        self.numbers = itertools.count(1)
        self.received = []  # messages of qubes-guid: type, window, content
        self.vchan = vchan.libvchan_server_init(0, 6000, 65536, 65536)
        assert self.vchan, "the qube cannot listen"
        self.log = open("/tmp/guid.log", "w+")
        fd = os.open(f"/proc/self/fd/{file.fileno()}", mode)
        self.guid = subprocess.Popen(
            [f"{ROOT}/build/windows/qubes-guid", "-f", "-d", str(CID), "-N", NAME, "-c",
             hex(COLOUR), "-C", f"{ROOT}/tests/windows/guid.conf"],
            pass_fds=[fd], user=user, group=user, extra_groups=[], umask=0o77,
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            env={"PATH": "/usr/bin", "DISPLAY": display, "XAUTHORITY": cookie,
                 "LD_LIBRARY_PATH": f"{ROOT}/build:{ROOT}/build/windows",
                 "LD_PRELOAD": f"{ROOT}/build/standin.so",
                 "STANDIN_CID": "2", "ANYQUBE_WINDOWS": str(fd)})
        os.close(fd)
        file.close()  # the mapping stays

    def connect(self):
        """Waits for qubes-guid and agrees on the version of the protocol."""
        self.wait(lambda: vchan.libvchan_is_open(self.vchan) == 1)
        self.write(struct.pack("<I", 1 << 16 | 8))
        self.wait(lambda: len(self.input) >= 20)
        version, *self.screen = struct.unpack("<I2I8x", self.input[:20])
        assert version == 1 << 16 | 8, hex(version)
        self.input = self.input[20:]
        return self

    def write(self, data):
        if vchan.libvchan_is_open(self.vchan) != 1:
            raise Gone(self.guid_said())
        sent = 0
        while sent < len(data):
            count = vchan.libvchan_write(self.vchan, data[sent:], len(data) - sent)
            if count <= 0:
                raise Gone(self.guid_said())
            sent += count

    def send(self, kind, window, content=b""):
        self.write(struct.pack("<3I", kind, window, len(content)) + content)

    def read(self, seconds=0.0):
        """Takes what qubes-guid has sent, and waits at most this long for it."""
        fd = vchan.libvchan_fd_for_select(self.vchan)
        if select.select([fd], [], [], seconds)[0]:
            vchan.libvchan_wait(self.vchan)
        while (count := vchan.libvchan_data_ready(self.vchan)) > 0:
            data = ctypes.create_string_buffer(count)
            count = vchan.libvchan_read(self.vchan, data, count)
            self.input += data.raw[:max(count, 0)]

    def messages(self, seconds=0.0):
        self.read(seconds)
        while len(self.input) >= 12:
            kind, window, length = struct.unpack("<3I", self.input[:12])
            if len(self.input) < 12 + length:
                break
            self.received.append((kind, window, self.input[12:12 + length]))
            self.input = self.input[12 + length:]
        return self.received

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while not ready():
            if self.guid.poll() is not None or time.monotonic() > end:
                raise Gone(self.guid_said())
            self.read(0.05)

    def guid_said(self):
        self.log.flush()
        with open(self.log.name, errors="replace") as log:
            lines = [line for line in log.read().splitlines() if line]
        return f"qubes-guid: {self.guid.poll()}, " + " | ".join(lines[-5:])

    # What a normal qube does.

    def open(self, x, y, width, height, title=None, menu=False, picture=None):
        window = Window(next(self.numbers), x, y, menu)
        self.windows[window.number] = window
        self.send(CREATE, window.number, struct.pack("<2i4I", x, y, width, height, 0, menu))
        if title is not None:
            self.send(TITLE, window.number, title.encode().ljust(128, b"\0"))
        self.draw(window, width, height, picture or os.urandom(width * height * 4))
        self.send(MAP, window.number, struct.pack("<2I", 0, menu))
        return window

    def close(self, window):
        del self.windows[window.number]
        self.send(DESTROY, window.number)

    def draw(self, window, width, height, picture):
        """A new picture, in other pages of the memory."""
        pages = -(-width * height * 4 // PAGE)
        if window_memory.START + (self.free + pages) * PAGE > len(self.memory):
            self.free = 0
        window.width, window.height, window.first = width, height, self.free
        self.free += pages
        self.change(window, 0, 0, width, height, picture, tell=False)
        self.send_picture(window.number, width, height, range(window.first, window.first + pages))
        self.update(window.number, 0, 0, width, height)

    def change(self, window, x, y, width, height, part, tell=True):
        """Draws a part of the picture and says so."""
        whole = bytearray(window.picture if tell else width * height * 4)
        start = window_memory.START + window.first * PAGE
        for row in range(height):
            at = ((y + row) * window.width + x) * 4
            line = part[row * width * 4:(row + 1) * width * 4]
            whole[at:at + len(line)] = line
            self.memory[start + at:start + at + len(line)] = line
        window.picture = bytes(whole)
        if tell:
            self.update(window.number, x, y, width, height)

    def send_picture(self, number, width, height, pages, kind=0):
        self.send(PICTURE, number, struct.pack("<4I", kind, width, height, 24) +
                  b"".join(struct.pack("<I", page) for page in pages))

    def update(self, number, x, y, width, height):
        self.send(UPDATE, number, struct.pack("<2i2I", x, y, width, height))

    def configure(self, window, x, y, width, height):
        window.x, window.y = x, y
        self.send(CONFIGURE, window.number, struct.pack("<2i3I", x, y, width, height, window.menu))

    def leave(self):
        """The qube has gone."""
        vchan.libvchan_close(self.vchan)
        self.vchan = None  # closing it again does nothing

    def stop(self):
        self.guid.kill()
        self.guid.wait()
        self.leave()
        self.log.close()
