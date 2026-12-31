# SPDX-License-Identifier: GPL-2.0-or-later
"""A hostile qube must not be able to do more than end its own qubes-guid. Started by run.sh."""
import fcntl
import os
import random
import struct
import subprocess
import threading

from check import GUID, XSERVER, Screen, ok, prepare
from qube import (BORDER, CONFIGURE, CREATE, DESTROY, MAP, PICTURE, TITLE, UPDATE, Gone,
                  window_memory)

PAGES = 64 * 256  # of the window memory
UNMAP, OLD_PICTURE, DOCK, HINTS, FLAGS, CLASS, CURSOR = 133, 135, 143, 144, 145, 146, 148
LENGTHS = {CREATE: 24, DESTROY: 0, MAP: 8, UNMAP: 0, CONFIGURE: 20, UPDATE: 16, TITLE: 128,
           DOCK: 0, HINTS: 36, FLAGS: 8, CLASS: 128, CURSOR: 4}
HUGE = 2**32 - 1


def attack(screen, what, action, reason=None):
    """reason: qubes-guid must end by itself with 1 and say this. Without one, it must do nothing
    and still show a new picture. A crash (a negative code) is a failure in both cases."""
    qube = screen.qube().connect()
    window = qube.open(20, 20, 100, 90, "normal")
    screen.check(qube, None)
    try:
        action(qube, window.number)
        if not reason:
            qube.draw(window, 100, 90, os.urandom(100 * 90 * 4))
            screen.check(qube, None)
    except Gone:
        assert reason, f"{what}: {qube.guid_said()}"
    if reason:
        try:
            code = qube.guid.wait(10)
        except subprocess.TimeoutExpired:
            code = "still running"
        said = qube.guid_said()
        assert code == 1 and reason in said, f"{what}: {code}, {said}"
    qube.stop()
    qube.windows.clear()
    screen.check(qube, None)  # the X server answers, and nothing is left on the screen
    ok(f"{what}: " + (f"qubes-guid ends ({reason})" if reason else "nothing happens"))


def messages(screen):
    def picture(width, height, pages, kind=0):
        return lambda qube, number: qube.send_picture(number, width, height, pages, kind)

    def raw(kind, content=b"", length=None, window=None):
        length = len(content) if length is None else length
        return lambda qube, number: qube.write(
            struct.pack("<3I", kind, number if window is None else window, length) + content)

    def updates(qube, number):
        for place in 0, 1, HUGE, 2**31 - 1, 2**31:
            for size in 0, 1, 2**31 - 1, HUGE:
                qube.send(UPDATE, number, struct.pack("<4I", place, place, size, size))

    def small(qube, number):
        qube.send_picture(number, 10, 10, [1])
        qube.update(number, 0, 0, 16384, 6144)
        qube.update(number, 90, 80, 100, 100)

    outside, pieces = "not in the window memory", "not in one piece"
    large = "Width or height too large"
    for what, (reason, action) in {
            "the page after the last one": (outside, picture(32, 32, [PAGES])),
            "the last page and one more": (outside, picture(64, 32, [PAGES - 1, PAGES])),
            "the last page before the start": (outside, picture(32, 32, [HUGE])),
            "the header": (outside, picture(32, 32, [2**32 - 512])),
            "from the header into the memory": (outside, picture(64, 32, [HUGE, 0])),
            "no pages": (outside, picture(0, 0, [])),
            "pages in two pieces": (pieces, picture(64, 32, [5, 7])),
            "the same page twice": (pieces, picture(64, 32, [5, 5])),
            "pages in the wrong order": (pieces, picture(64, 32, [6, 5])),
            "too few pages for the size": ("too small image", picture(640, 480, range(3))),
            "too many pages": ("invalid body size", picture(32, 32, range(98305))),
            "a width that overflows": (large, picture(0x40000001, 4, range(3))),
            "the largest width and height": (large, picture(HUGE, HUGE, range(3))),
            "a picture that is too wide": (large, picture(16385, 1, range(17))),
            "a picture that is too high": (large, picture(1, 6145, range(7))),
            "an unknown kind of picture": ("unknown window dump", picture(32, 32, [1], 7)),
            "half a page number": ("invalid body size", raw(
                PICTURE, struct.pack("<5IH", 0, 32, 32, 24, 1, 0))),
            "a picture message without its header": ("too short", raw(PICTURE, bytes(8))),
            "a picture message with a huge length": ("invalid body size", raw(
                PICTURE, struct.pack("<4I", 0, 32, 32, 24), HUGE - 15)),
            "the old message for pictures": ("sent a MSG_MFNDUMP", raw(
                OLD_PICTURE, struct.pack("<8I", 0, 32, 32, 24, 0, 1, 0, 1))),
            "an unknown message": ("unknown msg type", raw(9999)),
            "a message that only qubes-guid sends": ("unknown msg type", raw(124, bytes(20))),
            "a message for an unknown window": ("without CREATE", raw(MAP, bytes(8), window=99)),
            "the same window twice": ("already existing", raw(
                CREATE, struct.pack("<2i4I", 0, 0, 9, 9, 0, 0))),
    }.items():
        attack(screen, what, action, reason)
    for kind, length in LENGTHS.items():
        for wrong in {length + 1, max(length - 1, 1), HUGE}:
            attack(screen, f"message {kind} with length {wrong}, not {length}",
                   raw(kind, bytes(length), wrong, window=99 if kind == CREATE else None),
                   "incorrect untrusted_len")
    for what, action in {
            "the last page alone": picture(32, 32, [PAGES - 1]),
            "a picture smaller than its window": small,
            "changes in impossible places": updates,
            "a window with a negative size": raw(
                CREATE, struct.pack("<2i4I", 0, 0, 2**31, 2**31, 0, 0), window=99),
            "a change to a window without size": raw(CONFIGURE, bytes(20)),
            "an unknown mouse pointer": raw(CURSOR, struct.pack("<I", 9999)),
    }.items():
        attack(screen, what, action)


def false_border(screen):
    """The qube paints a false colour over its whole picture, and reports a change at each edge."""
    qube = screen.qube().connect()
    width, height, size = 200, 150, 2 * BORDER
    for menu in False, True:
        window = qube.open(20 + 300 * menu, 20, width, height, menu=menu)
        screen.check(qube, None)
        for x, y, w, h in ((size, 0, width - 2 * size, size),  # each touches only one edge
                           (size, height - size, width - 2 * size, size),
                           (0, size, size, height - 2 * size),
                           (width - size, size, size, height - 2 * size),
                           (0, 0, width, height)):
            qube.change(window, x, y, w, h, struct.pack("<I", 0x00cc00) * (w * h))
            screen.check(qube, None)
    qube.stop()
    qube.windows.clear()
    screen.check(qube, None)
    ok("a false border in another colour does not cover the real one")


def half_message(screen):
    qube = screen.qube().connect()
    window = qube.open(20, 20, 100, 90)
    screen.check(qube, None)
    qube.write(struct.pack("<3I", PICTURE, window.number, 20) + bytes(7))
    screen.check(qube, None)
    assert qube.guid.poll() is None, qube.guid_said()
    qube.leave()
    assert qube.guid.wait(15) == 0, qube.guid_said()
    qube.stop()
    ok("half a message: qubes-guid waits, and ends when the qube goes away")


def changing_memory(screen):
    """The qube writes to the picture and to the header all the time while they are shown."""
    qube = screen.qube().connect()
    width, height = 1200, 700
    window = qube.open(0, 0, width, height, "changing")
    done, rounds = threading.Event(), 0
    noise = os.urandom(1 << 20)

    def write():
        nonlocal rounds
        while not done.is_set():
            start = window_memory.START + random.randrange(width * height * 4 - len(noise))
            qube.memory[start:start + len(noise)] = noise
            qube.memory[0:window_memory.START] = noise * 2
            rounds += 1
    writer = threading.Thread(target=write)
    writer.start()
    try:
        pages = range(window.first, window.first + -(-width * height * 4 // 4096))
        for _ in range(500):
            qube.send_picture(window.number, width, height, pages)
            qube.update(window.number, 0, 0, width, height)
            qube.messages(0.002)
    finally:
        done.set()
        writer.join()
    assert rounds > 500, rounds
    qube.draw(window, width, height, os.urandom(width * height * 4))
    screen.check(qube, None)
    qube.stop()
    ok(f"500 pictures while the qube changes picture and header ({rounds} times)")


def many_windows(screen):
    qube = screen.qube().connect()
    for _ in range(600):
        qube.close(qube.open(0, 0, 30, 30))
    for at in range(500):
        qube.open(at % 25 * 50, at // 25 * 40, 30, 30)
    screen.check(qube, "600 windows one after the other, then 500 at once")
    qube.send(CREATE, 9999, struct.pack("<2i4I", 0, 0, 9, 9, 0, 0))
    assert qube.guid.wait(15) == 1 and "more than 500" in qube.guid_said(), qube.guid_said()
    qube.stop()
    ok("window 501 ends qubes-guid")


TRY_TO_WRITE = """
import mmap, os, sys
fd = int(sys.argv[1])
assert mmap.mmap(fd, 0, prot=mmap.PROT_READ)[4096:4111] == b"NVDIMM_DAX_INFO"
for what, action in {
        "open for writing": lambda: os.open(f"/proc/self/fd/{fd}", os.O_RDWR),
        "write": lambda: os.pwrite(fd, b"x", 0),
        "shorten": lambda: os.ftruncate(fd, 4096),
        "change the mode": lambda: os.fchmod(fd, 0o666),
        "map for writing": lambda: mmap.mmap(fd, 0, prot=mmap.PROT_READ | mmap.PROT_WRITE),
}.items():
    try:
        action()
    except OSError as error:
        print(f"ok: the user of qubes-guid cannot {what}: {error.strerror}", flush=True)
    else:
        sys.exit(f"FAIL: the user of qubes-guid can {what}")
"""
WHAT_IT_HAS = """
import os, sys
pid = sys.argv[1]
for line in open(f"/proc/{pid}/maps"):
    if "anyqube-windows" in line:
        print("map", line.split()[1])
for fd in os.listdir(f"/proc/{pid}/fd"):
    if "anyqube-windows" in os.readlink(f"/proc/{pid}/fd/{fd}"):
        print("file")
"""


def as_user(user, code, argument, **options):
    result = subprocess.run(["/usr/bin/python3", "-c", code, str(argument)], user=user, group=user,
                            extra_groups=[], stdout=subprocess.PIPE, text=True, **options)
    assert result.returncode == 0, result.stdout
    return result.stdout


def writing(screen):
    file = window_memory.create(64, 0)
    fd = os.open(f"/proc/self/fd/{file.fileno()}", os.O_RDONLY)
    print(as_user(GUID, TRY_TO_WRITE, fd, pass_fds=[fd]), end="")

    qube = screen.qube().connect()
    window = qube.open(20, 20, 100, 90)
    screen.check(qube, None)
    assert as_user(GUID, WHAT_IT_HAS, qube.guid.pid) == ""
    ok("a running qubes-guid has neither the file nor a mapping of it")
    assert as_user(XSERVER, WHAT_IT_HAS, screen.server.pid) == "map r--s\n"
    ok("the X server has one mapping, only for reading")
    qube.close(window)
    qube.stop()

    unsealed = open(os.memfd_create("anyqube-windows", os.MFD_ALLOW_SEALING), "r+b")
    unsealed.truncate(66 << 20)
    half = open(os.memfd_create("anyqube-windows", os.MFD_ALLOW_SEALING), "r+b")
    half.truncate(66 << 20)
    fcntl.fcntl(half, fcntl.F_ADD_SEALS, fcntl.F_SEAL_GROW)
    growing = open(os.memfd_create("anyqube-windows", os.MFD_ALLOW_SEALING), "r+b")
    growing.truncate(66 << 20)
    fcntl.fcntl(growing, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SHRINK)
    for what, message, options in (
            ("open for writing", "not open for reading only", {"mode": os.O_RDWR}),
            ("without seals", "size of the window memory can change", {"file": unsealed}),
            ("that can shrink", "size of the window memory can change", {"file": half}),
            ("that can grow", "size of the window memory can change", {"file": growing}),
            ("of 4094 MiB", "wrong size", {"memory": 4094})):
        qube = screen.qube(**options)
        assert qube.guid.wait(15) == 1 and message in qube.guid_said(), qube.guid_said()
        qube.stop()
        ok(f"qubes-guid refuses a window memory {what}")

    qube = screen.qube(memory=4092).connect()
    qube.free = 4092 * 256 - 8  # the last 8 pages
    qube.open(20, 20, 128, 64)
    screen.check(qube, "the last pages of a window memory of 4092 MiB")
    qube.stop()


def main():
    screen = prepare()
    try:
        for test in messages, false_border, half_message, changing_memory, many_windows, writing:
            test(screen)
        assert screen.server.poll() is None
        ok("the X server still runs")
    finally:
        screen.server.terminate()


if __name__ == "__main__":
    main()
