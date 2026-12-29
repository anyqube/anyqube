#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs one qube until it shuts down. The name of FILE is the name of the qube.

Ctrl-C or SIGTERM ends the VM at once, like a power cut. See README.md."""
import argparse
import ctypes
import errno
import fcntl
import json
import os
import pathlib
import random
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import time

import qemu

STATE = "/run/anyqube"
STOP_SIGNALS = signal.SIGTERM, signal.SIGINT, signal.SIGHUP
PR_SET_PDEATHSIG = 1
VHOST_VSOCK_SET_GUEST_CID = 0x4008AF60
libc = ctypes.CDLL(None)


class Refused(ValueError):
    """The qube cannot start. The text says why."""


def check_name(name):
    """The name goes into socket paths, so it must be checked before any use."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,30}", name):
        raise Refused(f"bad qube name {name!r}")
    # QubesDB names its sockets qubesdb.NAME.sock and qubesdb.NAME.ro.sock, and its
    # own local one qubesdb.ro.sock. These names would delete a socket of another.
    if name == "ro" or name.endswith(".ro"):
        raise Refused(f"bad qube name {name!r}: 'ro' is reserved by QubesDB")
    return name


def read_settings(path):
    with open(path, encoding="utf-8") as file:
        settings = json.load(file)
    if not isinstance(settings, dict):
        raise Refused(f"{path}: not a JSON object")
    wrong = settings.keys() ^ {"version", "kernel", "initrd", "memory"}
    if wrong:
        raise Refused(f"{path}: unknown or missing: {', '.join(sorted(wrong))}")
    if settings["version"] != 1:
        raise Refused(f"{path}: version must be 1")
    if type(settings["memory"]) is not int or not 64 <= settings["memory"] <= 1 << 20:
        raise Refused(f"{path}: memory must be 64 to {1 << 20} (MiB)")
    for key in "kernel", "initrd":
        value = settings[key]
        if not (isinstance(value, str) and os.path.isabs(value) and os.path.isfile(value)):
            raise Refused(f"{path}: {key} must be the full path of a file")
    return settings


def take_lock(name):
    """The children inherit the lock, so it is free only when all three have ended."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    lock = open(f"{STATE}/{name}.lock", "w")
    for _ in range(20):  # a killed runner's children need a moment to end
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            time.sleep(0.1)
    raise Refused(f"{name} is already running")


def claim_cid():
    """Returns an open vhost-vsock device with a CID that no other VM has, and the CID."""
    vhost = open("/dev/vhost-vsock", "r+b", buffering=0)
    while True:
        cid = random.randint(3, 65535)
        try:
            fcntl.ioctl(vhost, VHOST_VSOCK_SET_GUEST_CID, struct.pack("Q", cid))
            return vhost, cid
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise


def spawner(lock, children):
    def spawn(arguments, fds=(), **options):
        runner = os.getpid()

        def tie():
            """Have the kernel kill this child when the runner ends in any way."""
            failed = libc.prctl(PR_SET_PDEATHSIG, ctypes.c_ulong(signal.SIGKILL))
            if failed or os.getppid() != runner:  # or it ended before that call
                os._exit(126)

        children.append(subprocess.Popen(
            arguments, pass_fds=(lock.fileno(), *fds), preexec_fn=tie,
            stdin=subprocess.DEVNULL, start_new_session=True, **options))
        return children[-1]
    return spawn


def start_qubesdb(spawn, name, cid):
    """Start the daemon. With NOTIFY_SOCKET it stays our child and says when it is ready."""
    path = f"{STATE}/{name}.notify"
    pathlib.Path(path).unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
        notify.bind(path)
        notify.settimeout(10)
        daemon = spawn(["qubesdb-daemon", str(cid), name],
                       env={**os.environ, "NOTIFY_SOCKET": path})
        if notify.recv(100) != b"READY=1":
            raise Refused("QubesDB did not start")
    return daemon


def run(name, settings, console):
    children = []
    for number in STOP_SIGNALS:
        signal.signal(number, signal.default_int_handler)
    spawn = spawner(take_lock(name), children)
    vhost, cid = claim_cid()  # stays open, so the CID is ours until the daemon has ended
    try:
        vm, resume = qemu.start(spawn, settings, vhost, cid, console)
        daemon = start_qubesdb(spawn, name, cid)
        if spawn(["qubesdb-cmd", "-c", "write", "-d", name, "/name", name]).wait(10):
            raise Refused("could not write /name to QubesDB")
        resume()
        print(f"{name} is running with CID {cid}", flush=True)
        select.select([os.pidfd_open(vm.pid), os.pidfd_open(daemon.pid)], [], [])
        return 0 if vm.poll() == 0 else 1
    finally:
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        for child in children:  # the VM first
            child.send_signal(signal.SIGKILL if child is children[0] else signal.SIGTERM)
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", metavar="FILE", help="settings of the qube, in JSON")
    parser.add_argument("--console", metavar="LOG", default=os.devnull,
                        help="write the VM's console to this file; do not trust its content")
    options = parser.parse_args()
    try:
        name = check_name(os.path.basename(options.file))
        with open(options.console, "ab") as console:
            return run(name, read_settings(options.file), console)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        return f"not started or stopped early: {error}"
    except KeyboardInterrupt:
        return 1


if __name__ == "__main__":
    sys.exit(main())
