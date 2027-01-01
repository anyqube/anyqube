# SPDX-License-Identifier: GPL-2.0-or-later
"""Holds back the lines that QubesDB and qrexec also write when a qube stops normally. They are shown
if something went wrong. See docs/design.md."""
import contextlib
import fcntl
import os
import re
import select
import signal

import qemu

# Only a whole line counts. qrexec writes the time, its process and the place in its source first.
QUBESDB = re.compile(rb"vchan closed|reconnecting|terminating")
QREXEC = re.compile(rb"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:.]+ qrexec-daemon\[[0-9]+\]: "
                    rb"qrexec-daemon\.c:[0-9]+:\w+: qrexec-agent has disconnected")
MAX_HELD = 20  # a normal stop has up to three; more mean that something is wrong
MAX_LINE = 4096


class HeldLines:
    """The error output of one program. Its known lines wait here, all others are shown at once."""
    def __init__(self, known):
        self.known, self.line, self.held, self.holds = known, b"", [], True
        self.cut = False  # the start of this line was too long to wait for its end, and is shown
        # Both ends stay open here, so the pipe never looks closed to select().
        self.pipe, self.end = os.pipe()
        os.set_blocking(self.pipe, False)

    def fileno(self):
        return self.pipe

    def read(self):
        """Reads a little, so that the runner can do something else. Returns whether it did."""
        try:
            data = os.read(self.pipe, MAX_LINE)
        except BlockingIOError:
            return False
        *ends, self.line = (self.line + data).split(b"\n")
        for line in ends:
            self.take(line)
            self.cut = False
        if len(self.line) > MAX_LINE:
            self.cut = True
            self.take(self.line)
            self.line = b""
        return True

    def take(self, line):
        if self.cut or not self.holds or not self.known.fullmatch(line):
            qemu.say(line.decode(errors="replace"))
            return
        self.held.append(line)
        if len(self.held) > MAX_HELD:
            self.holds = False
            self.show()

    def show(self):
        for line in self.held:
            qemu.say(line.decode(errors="replace"))
        self.held = []

    def finish(self, failed):
        """After the end of the program. Another process may still have the pipe, so this does not
        wait for its end, and reads no more than a pipe holds. If the terminal takes nothing, it
        stops: these lines must not push the messages of the runner out of the queue."""
        for _ in range(100):
            if qemu.behind() and select.select([self], [], [], 0)[0]:
                qemu.finish(1)
                if qemu.behind():
                    qemu.say("more lines of QubesDB or qrexec, which are not shown")
                    self.line = b""  # its end is among them
                    break
            if not self.read():
                break
        if self.line:
            self.take(self.line)
        if failed:
            self.show()
        os.close(self.pipe)
        os.close(self.end)


def read_at_once(outputs):
    """Until stop_reading_at_once(), the kernel interrupts the runner for each new line. It starts
    programs in that time and waits for them, and it cannot have a thread yet: see
    qemu.stop_waiting()."""
    state = {"busy": False, "again": False}

    def read(*_):
        state["again"] = True
        if state["busy"]:  # this has interrupted itself
            return
        state["busy"] = True
        try:
            while state["again"]:
                state["again"] = False
                for output in outputs:
                    with contextlib.suppress(OSError):
                        while output.read():
                            pass
        finally:
            state["busy"] = False
    signal.signal(signal.SIGIO, read)
    for output in outputs:
        fcntl.fcntl(output, fcntl.F_SETOWN, os.getpid())
        fcntl.fcntl(output, fcntl.F_SETFL, fcntl.fcntl(output, fcntl.F_GETFL) | os.O_ASYNC)


def stop_reading_at_once():
    signal.signal(signal.SIGIO, signal.SIG_IGN)
