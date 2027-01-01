# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts a VM with QEMU and waits for its end. Nothing else in the runner knows about QEMU."""
import contextlib
import json
import os
import queue
import re
import select
import signal
import socket
import subprocess
import threading
import time

import disks
import network
import startup
import window_memory

# QEMU's own seccomp filter. QEMU ends if it cannot set it.
SANDBOX = ["-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
# A kernel panic also resets the VM.
ENDS = {"guest-shutdown": 0, "guest-reset": "the VM crashed or restarted"}
MAX_LINE = 65536
STOP_SECONDS = 90
PRESS_SECONDS = 3  # a VM that still boots can miss the power button
RETRY_SECONDS = 3
MAX_TEXT = 200
# How many rows of the terminal the text of a VM may fill in one start. First progress stops, then
# repairs, then failed steps of Fedora, then what stops the VM. So each still has room after those
# before it.
PROGRESS, REPAIRS, FAILED, FATAL = 300, 400, 470, 500
SLOW_SECONDS = 10  # systemd repeats the line of a slow step twice a second
STEP = re.compile(r"\[[ *]+\] (?:\(\d+ of \d+\) )?A start job is running for (.+)")
PROBLEM = re.compile(r"\[(?:FAILED|DEPEND| TIME )\] .+")


MAX_WAITING = 1000  # messages that the terminal has not taken yet
waiting = None  # these messages, once a VM runs


def write(output, data):
    """The terminal may be gone; the qube must still stop cleanly then."""
    with contextlib.suppress(OSError):
        os.write(output, data)


def say(text, output=2):
    """Tell the owner. While a VM runs, this never waits for the terminal, which takes nothing after
    Ctrl-S or when a connection is lost: the runner must go on to watch the firewall rule, the
    signals and the VM. If too many messages wait, the oldest is lost: the newest can be why the
    qube ended."""
    data = f"{text}\n".encode(errors="replace")
    if waiting is None:
        write(output, data)
        return
    if waiting.full():
        with contextlib.suppress(queue.Empty):  # the thread has just taken it
            waiting.get_nowait()
    waiting.put_nowait((output, data))  # only this thread adds messages, so there is room


def behind():
    """Whether so many messages wait that the runner should take no more from other programs."""
    return waiting is not None and waiting.qsize() > MAX_WAITING // 2


def deliver(messages):
    """Runs in a thread of its own, the only one that waits for the terminal."""
    signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())  # they are for the main one
    while True:
        message = messages.get()
        if isinstance(message, threading.Event):
            message.set()
        else:
            write(*message)


def stop_waiting():
    """From now on say() does not wait. Call it after the last child has started: a fork copies
    only one thread."""
    global waiting  # pylint: disable=global-statement
    if waiting is None:
        waiting = queue.Queue(MAX_WAITING)
        threading.Thread(target=deliver, args=(waiting,), daemon=True).start()


def finish(seconds=5):
    """Before the runner ends, the terminal has a moment to take the last messages."""
    if waiting is not None:
        done, end = threading.Event(), time.monotonic() + seconds
        with contextlib.suppress(queue.Full):
            waiting.put(done, timeout=seconds)
            done.wait(max(0, end - time.monotonic()))


def columns():
    """The width of the owner's terminal, or None if the messages go elsewhere."""
    try:
        return os.get_terminal_size(2).columns or None
    except OSError:
        return None


class Control:
    """QEMU's control socket. QEMU may be hostile, so nothing here waits for it."""
    def __init__(self, ours):
        self.socket, self.rest, self.messages = ours, b"", []
        ours.setblocking(False)

    def send(self, command):
        with contextlib.suppress(OSError):  # it has ended, or does not read
            self.socket.send(json.dumps({"execute": command}).encode() + b"\n")

    def read(self):
        """Adds what has arrived to messages. Returns whether QEMU has the socket open."""
        try:
            data = self.socket.recv(MAX_LINE)
        except BlockingIOError:
            return True
        except ConnectionResetError:
            data = b""
        *lines, self.rest = (self.rest + data).split(b"\n")
        if max(map(len, (*lines, self.rest))) > MAX_LINE:
            raise ValueError("QEMU sent an overlong control message")
        try:
            self.messages += map(json.loads, lines)
        except RecursionError:
            raise ValueError("QEMU sent a deeply nested control message") from None
        if not all(isinstance(message, dict) for message in self.messages):
            raise ValueError("QEMU sent a bad control message")
        return bool(data)


class Console:
    """Copies the VM's console to the log. While the VM starts, it shows what our own files in it
    report, and which steps of Fedora are slow or fail. Every program in the VM can write such
    lines, so each row begins with the name of the qube."""
    def __init__(self, pipe, log, name="the VM"):
        self.pipe, self.log, self.name = pipe, log, name
        self.line, self.failed, self.ready = b"", False, False
        self.started = False  # set from outside when the start is over
        self.rows, self.full, self.next = 0, 0, 0
        self.session = False
        os.set_blocking(pipe, False)

    def read(self):
        """Returns whether more can follow."""
        try:
            data = os.read(self.pipe, 65536)
        except BlockingIOError:
            return True
        with contextlib.suppress(OSError):  # a full disk must not end the qube
            os.write(self.log.fileno(), data)
        *ends, rest = data.split(b"\n")
        for end in ends:
            self.show(self.line + end)
            self.line = b""
        self.line = (self.line + rest)[:2 * MAX_TEXT]
        return bool(data)

    def show(self, line):
        text = "".join(chr(byte) for byte in line[:2 * MAX_TEXT] if 32 <= byte < 127)
        word, _, rest = text.removeprefix("ANYQUBE-INIT ").partition(" ")
        if not text.startswith("ANYQUBE-INIT "):
            self.fedora(text)
        elif word == "FAIL":
            self.failed = True
            self.tell(rest, FATAL)
        elif word in ("NOTE", "PROGRESS") and not self.ready:
            self.tell(rest, REPAIRS if word == "NOTE" else PROGRESS)
        self.ready |= text == "ANYQUBE-INIT READY"  # the private disk is mounted
        self.session |= text == "ANYQUBE-INIT SESSION"  # programs can open windows

    def fedora(self, text):
        if self.started:
            return
        if PROBLEM.fullmatch(text):
            self.tell(text, FAILED)
        elif (step := STEP.fullmatch(text)) and time.monotonic() >= self.next:
            self.next = time.monotonic() + SLOW_SECONDS
            self.tell(f"waiting for {step[1]}", PROGRESS)

    def tell(self, text, limit):
        """Splits what is wider than the terminal. A row that the terminal begins by itself has no
        name, and could look like a message of the runner."""
        if limit <= self.full:
            return
        text, start = text[:MAX_TEXT], f"{self.name} | "
        width = max(10, (columns() or MAX_TEXT + len(start)) - len(start))
        rows = [text[at:at + width] for at in range(0, len(text), width)]
        if self.rows + len(rows) >= limit:  # the last one is for this
            self.full = limit
            rows = ["more, which is not shown"] if self.rows < limit else []
        self.rows += len(rows)
        for row in rows:
            say(start + row)


class Space:
    """QEMU pauses the VM when the host has no space for a write, and keeps the write. This
    lets the VM continue again and again. While there is no space, QEMU pauses it at once."""
    def __init__(self, control, places):
        """places: what the owner knows each disk by."""
        self.control, self.places, self.place = control, places, None
        self.full, self.tried, self.next, self.named, self.warned = False, False, 0, set(), False

    def read(self, message, stopping):
        event, data = message.get("event"), message.get("data")
        if event == "BLOCK_IO_ERROR" and isinstance(data, dict):  # comes before STOP
            self.place = self.places.get(str(data.get("node-name")))
        elif event == "STOP":
            self.tried, self.next = False, time.monotonic() + RETRY_SECONDS
            self.control.send("query-status")
        elif event == "SHUTDOWN" and self.full and self.tried:
            self.runs()  # it could only shut down because it went on
        status = message.get("return")
        if not isinstance(status, dict) or "status" not in status:
            return
        # Any other pause, such as an error of KVM, is not ours to end.
        self.full = status["status"] == "io-error"
        if self.full and self.place not in self.named:
            self.named.add(self.place)
            say(f"the disk with {self.place or 'a file of the qube'} is full. "
                "The qube is paused until there is space")
        if self.full and stopping and not self.warned:
            self.warned = True
            say("the qube cannot stop cleanly before there is space")

    def stop(self):
        """Try at once. Space may be back since the last time."""
        if self.full and not self.tried:
            self.next = 0

    def runs(self):
        self.full, self.named, self.warned = False, set(), False
        say("there is space again. The qube continues")

    def retry(self):
        if not self.full or time.monotonic() < self.next:
            return
        if self.tried:  # and not paused since then
            self.runs()
        else:
            self.control.send("cont")
            self.tried, self.next = True, time.monotonic() + RETRY_SECONDS


def disk_options(files):
    options = ["-object", "rng-random,id=rng,filename=/dev/urandom",
               "-device", "virtio-rng-pci,rng=rng"]
    for number, name in enumerate(("root", "layer", "swap", "private", "modules")):
        common = {"read-only": name in ("root", "modules"), "discard": "unmap",
                  "cache": {"no-flush": name in ("layer", "swap")}}
        options += [
            "-add-fd", f"fd={files[name].fileno()},set={number}",
            "-blockdev", json.dumps({
                "driver": "raw", "node-name": name, **common, "file": {
                    "driver": "file", "filename": f"/dev/fdset/{number}", **common}}),
            "-device", f"virtio-blk-pci,drive={name},serial=anyqube-{name},werror=enospc"]
    return options


def start(spawn, settings, vhost, cid, console, files=None, windows=None, card=None,
          name="the VM", outputs=()):
    """Start a paused VM. The open device vhost already has the CID.

    spawn(arguments, fds, ...) starts a child process that inherits fds. files are the
    disks from disks.open_all, or None. windows is the memory from window_memory.create, or None.
    card is the socket to passt, or None for a VM without a network card. outputs are the
    held_lines.HeldLines of the daemons, which are read while the VM runs.
    Returns the process, a function that lets the VM run, and one that waits for its end
    and returns 0 if the VM powered itself off, or else what happened."""
    ours, theirs = socket.socketpair()
    kernel, initrd, extra, words, output, copy = (
        settings["kernel"], settings["initrd"], [], [], console, None)
    if files:
        # QEMU's user may not be able to enter the directories of these two.
        kernel, initrd = (f"/proc/self/fd/{files[name].fileno()}" for name in ("kernel", "initrd"))
        extra, words = disk_options(files), disks.kernel_options()
        pipe, output = os.pipe()
        copy = Console(pipe, console, name)
    machine, memory, more = "q35,accel=kvm,mem-merge=off", str(settings["memory"]), []
    if windows:
        machine += ",nvdimm=on"
        memory, more = window_memory.options(windows, settings["memory"])
    inherited = [*(files or {}).values(), *([windows] if windows else []),
                 *([card] if card else [])]
    if card:
        more = [*more, "-netdev", f"stream,id=net,server=off,addr.type=fd,addr.str={card.fileno()}",
                "-device", f"virtio-net-pci,netdev=net,mac={network.MAC},romfile="]
    with theirs:
        process = spawn([
            "qemu-system-x86_64", "-S", "-machine", machine, "-cpu", "host",
            "-m", memory, "-smp", "1", "-nodefaults", "-no-user-config",
            "-no-reboot", "-display", "none", "-nic", "none", "-serial", "stdio",
            "-chardev", f"socket,id=control,fd={theirs.fileno()}",
            "-mon", "chardev=control,mode=control",
            # QEMU sets the CID again. The kernel allows that on the same open device.
            "-device", f"vhost-vsock-pci,guest-cid={cid},vhostfd={vhost.fileno()}",
            *extra, *more, "-kernel", kernel, "-initrd", initrd,
            "-append", " ".join(["console=ttyS0 panic=-1 quiet", *words]), *SANDBOX,
        ], (theirs.fileno(), vhost.fileno(), *(file.fileno() for file in inherited)),
            stdout=output)
    if copy:
        os.close(output)
    control = Control(ours)

    def resume():
        stop_waiting()
        for command in "qmp_capabilities", "cont":
            control.send(command)
            end, reply = time.monotonic() + 10, {}
            while not reply.keys() & {"return", "error"}:  # skip the greeting and events
                if control.messages:
                    reply = control.messages.pop(0)
                elif not select.select([ours], [], [], max(0, end - time.monotonic()))[0]:
                    raise OSError(f"QEMU did not answer {command}")
                elif not control.read() and not control.messages:
                    reply = {"error": "QEMU ended"}
            if "error" in reply:
                raise OSError(f"QEMU refused {command}: {reply['error']}")

    def wait(daemons=None, signals=None, connection=None, desktop=None, start=None):
        """When one of the daemons, {name: process}, ends, the VM is stopped, or killed if
        signals is None.
        signals is a list to which the signal handlers add the time.
        connection is the network.Connection, or None, and desktop the guid.Windows, or None.
        The qube runs on without them, but is stopped if its windows have never worked.
        start is the startup.Startup of a VM with disks, or None. Until that VM is ready, only a
        second Ctrl-C kills it, and no time limit runs."""
        reason = why = began = limit = told = None
        ready_at = None if start else float("-inf")
        space = Space(control, {"private": settings.get("private"),
                                "layer": disks.TEMPORARY, "swap": disks.TEMPORARY})
        pressed, more, inputs = 0, True, [ours, *([copy.pipe] if copy else [])]
        while more:
            # A daemon whose lines cannot be shown waits, and the runner goes on.
            ready = select.select([*inputs, *(connection.watched if connection else []),
                                   *(() if behind() else outputs)], [], [], 0.5)[0]
            for output in outputs:
                if output in ready:
                    output.read()
            if connection:
                connection.look()
                if news := connection.news():
                    say(news)
            # In a qube that stops, the window program ends before the VM.
            if desktop and not why and began is None and (news := desktop.news()):
                say(news)
                if not desktop.connected:
                    why = news
                    if signals is None:
                        process.kill()
            elif desktop and not why and began is None and desktop.ready(copy and copy.session):
                say("programs of the qube can now open windows")
            if copy and copy.pipe in ready and not copy.read():
                inputs.remove(copy.pipe)  # QEMU has closed it
            if ours in ready:
                more = control.read()
            while control.messages:
                message = control.messages.pop(0)
                if message.get("event") == "SHUTDOWN":
                    data = message.get("data")
                    reason = str(data.get("reason")) if isinstance(data, dict) else None
                space.read(message, began is not None)
            space.retry()
            now = time.monotonic()
            ended = [name for name, daemon in (daemons or {}).items()
                     if daemon.poll() is not None]
            if not why and ended and more:  # not when the VM itself has ended
                why = f"its {ended[0]} ended"
                if not signals:  # or it stops already
                    say(f"{why}, so the qube has to stop")
                if signals is None:
                    process.kill()
            if start:
                if news := start.news(copy.ready, space.full, bool(why or signals)):
                    say(news)
                if start.failed and not why:
                    why = "it does not take commands"
                ready_at = start.ready_at
                stops = why or signals
                if start.answered and not copy.started and not stops:
                    say(f"{start.name} is ready and takes commands")
                # Unmounting can fail during a stop. That is no error of the start.
                copy.started |= bool(start.answered or ready_at is not None and stops)
            if desktop and ready_at is not None:
                desktop.start_clock()
            if signals is None or not (why or signals):
                continue
            if began is None:
                began = now
                space.stop()
                if desktop:
                    desktop.close()  # nobody asks for its news any more
            because = f". It had to stop because {why}" if why else ""
            if ready_at is None and start.killed():
                return f"the VM was killed because of a second Ctrl-C{because}"
            kills, text = bool(start.interrupts if ready_at is None else signals), ""
            if ready_at is None:
                text = startup.STOPPING
            elif limit is None:
                limit = now + STOP_SECONDS
                text = f"stopping the VM, which can take up to {STOP_SECONDS} seconds. "
            # Closing a terminal can send several signals at once. They count as one. Those from
            # before the VM was ready were not meant to kill it.
            if limit and signals and signals[-1] > ready_at and signals[-1] - signals[0] > 1:
                return f"the VM was killed because of a second signal{because}"
            if limit and now >= limit:
                return f"the VM did not stop within {STOP_SECONDS} seconds and was killed{because}"
            if told != (ready_at is None, kills):
                told = ready_at is None, kills
                say(text + startup.next_press(kills))
            if now - pressed >= PRESS_SECONDS:
                control.send("system_powerdown")
                pressed = now
        result = ENDS.get(reason, "the VM or its QubesDB was stopped")
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(5)
            for _ in range(100):  # what it wrote last; a pipe holds less than this
                if not copy or not copy.read():
                    break
        if reason is None and not why and process.returncode == -signal.SIGKILL:
            return "QEMU was killed, probably because this computer ran out of memory"
        if copy:
            # A VM that refuses to go on resets, which is an error already. This text may turn
            # success into an error, and nothing else: the VM can write what it wants.
            if copy.failed and result == 0:
                return "the VM reported a failure"
        # Without the VM they can end by themselves, but not by a signal.
        killed = [name for name, daemon in (daemons or {}).items() if (daemon.poll() or 0) < 0]
        if killed and not why and result == 0:
            return f"its {killed[0]} was killed while the VM stopped"
        if why and desktop and not desktop.connected and signals is None:
            return f"the VM was killed because {why}"
        if why and result == 0:
            return f"the VM was stopped cleanly because {why}"
        return f"{result}. It had to stop because {why}" if why else result

    return process, resume, wait
