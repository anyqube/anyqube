#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs one qube until it shuts down. The name of FILE is the name of the qube.

The exit code is 0 only if the VM powered itself off, not after a crash or a restart.
Ctrl-C or SIGTERM stops a VM with disks cleanly, and kills it when repeated or after 90
seconds. Until its private disk is ready, only a second Ctrl-C kills it. A VM without disks has
nothing to lose and ends at once. See DEVELOPMENT.md."""
import argparse
import base64
import contextlib
import ctypes
import errno
import fcntl
import functools
import itertools
import json
import os
import pathlib
import random
import re
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid

import disks
import guid
import held_lines
import lockdown
import network
import qemu
import startup
import window_memory

STATE = "/run/anyqube"
STOP_SIGNALS = signal.SIGTERM, signal.SIGINT, signal.SIGHUP
PR_SET_PDEATHSIG = 1
VHOST_VSOCK_SET_GUEST_CID = 0x4008AF60
MAX_SETTINGS = 65536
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
    if name == "dom0":
        raise Refused("bad qube name 'dom0': qrexec calls the host that")
    return name


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise Refused("the settings contain the same key twice")
    return dict(pairs)


def read_settings(path):
    # Without O_NONBLOCK, opening a named pipe waits for a writer.
    with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NONBLOCK)) as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise Refused(f"{path}: not a regular file")
        text = file.read(MAX_SETTINGS + 1)
    if len(text) > MAX_SETTINGS:
        raise Refused(f"{path}: larger than {MAX_SETTINGS} bytes")
    settings = json.loads(text.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(settings, dict):
        raise Refused(f"{path}: not a JSON object")
    disk_keys = {"template", "modules", "private"}
    paths = {"kernel", "initrd"} | (disk_keys if disk_keys & settings.keys() else set())
    wanted, optional = {"version", "memory"} | paths, {
        "windows", "window_memory", "label", "network"}
    wrong = [f"{what}: {', '.join(sorted(keys))}" for what, keys in (
        ("missing", wanted - settings.keys()),
        ("unknown", settings.keys() - wanted - optional)) if keys]
    if wrong:
        raise Refused(f"{path}: {'; '.join(wrong)}")
    if type(settings["version"]) is not int or settings["version"] != 1:
        raise Refused(f"{path}: version must be 1")
    if type(settings["memory"]) is not int or not 64 <= settings["memory"] <= 1 << 20:
        raise Refused(f"{path}: memory must be 64 to {1 << 20} (MiB)")
    windows = settings.get("windows", False)
    for key in "windows", "network":
        if type(settings.get(key, False)) is not bool:
            raise Refused(f"{path}: {key} must be true or false")
    if "window_memory" in settings and not windows:
        raise Refused(f"{path}: window_memory needs \"windows\": true")
    size = settings.get("window_memory", window_memory.DEFAULT)
    if type(size) is not int or size not in window_memory.SIZES:
        raise Refused(f"{path}: window_memory must be an even number from 64 to 4092 (MiB)")
    if (windows or "label" in settings) and settings.get("label") not in list(guid.LABELS):
        raise Refused(f"{path}: \"windows\": true needs a label, the colour of the border: "
                      + ", ".join(guid.LABELS))
    for key in sorted(paths):
        value = settings[key]
        if not (isinstance(value, str) and os.path.isabs(value) and os.path.isfile(value)):
            raise Refused(f"{path}: {key} must be the full path of a file")
    return settings


def host_zone(link="/etc/localtime", zones="/usr/share/zoneinfo"):
    """The name of this computer's time zone. Fedora makes a path out of it."""
    try:
        path = os.path.normpath(os.path.join(os.path.dirname(link), os.readlink(link)))
        zone = path.removeprefix(f"{zones}/")
        if zone != path and re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", zone):
            with open(path, "rb") as file:
                if file.read(4) == b"TZif":
                    return zone
    except OSError:
        pass
    raise Refused(f"unknown time zone: {link} is not a link to a zone in {zones}")


def host_keyboard(path="/etc/default/keyboard"):
    """The keyboard layout of this computer as LAYOUT+VARIANT+OPTIONS, which Fedora expects.
    Fedora puts these into a command, so only harmless characters may pass."""
    try:
        with open(path, encoding="utf-8") as file:
            text = file.read(MAX_SETTINGS)
        words = dict(word.split("=", 1) for word in shlex.split(text, comments=True) if "=" in word)
        layout = "+".join(words.get(f"XKB{key}", "") for key in ("LAYOUT", "VARIANT", "OPTIONS"))
        if len(layout) <= 200 and re.fullmatch(
                r"[A-Za-z0-9_][A-Za-z0-9_,-]*\+([A-Za-z0-9_,][A-Za-z0-9_,-]*)?"
                r"\+([A-Za-z0-9_,][A-Za-z0-9_,:-]*)?", layout):
            return layout.rstrip("+")
        why = "it names no layout that can be used"
    except (OSError, ValueError) as error:
        why = error
    qemu.say(f"cannot use the keyboard layout from {path}: {why}. The qube gets the American one")
    return "us"


def qube_settings(name, zone, keyboard=None):
    """What Fedora must have before it mounts the private disk. The settings file cannot
    change these: with the persistence "full", Fedora would relabel itself and power off.
    keyboard comes from host_keyboard, or is None for a qube without windows."""
    windows = {"/default-user": "user", "/qubes-gui-domain-xid": "0", "/keyboard-layout": keyboard}
    return {"/name": name, "/qubes-timezone": zone, "/qubes-vm-type": "AppVM",
            "/qubes-vm-persistence": "rw-only", "/qubes-vm-updateable": "False",
            "/qubes-service/meminfo-writer": "0", "/qubes-service/qubes-update-check": "0",
            "/qubes-gui-enabled": str(bool(keyboard)), **(windows if keyboard else {}),
            "/qubes-random-seed": base64.b64encode(os.urandom(64)).decode()}


def already_running(name):
    """Only the runner, QEMU and helpers of this qube have the lock open. passt closes it, but ends
    when they do."""
    return (f"{name} is already running. If it hangs, this ends it at once and can lose files: "
            f"sudo fuser -k -KILL {STATE}/{name}.lock")


def take_lock(name):
    """The children inherit the lock, so it is free only when all of them have ended."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    lock = open(f"{STATE}/{name}.lock", "w")
    for _ in range(20):  # a killed runner's children need a moment to end
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            time.sleep(0.1)
    raise Refused(already_running(name))


def claim_cid(last=65535):
    """Returns an open vhost-vsock device with a CID that no other VM has, and the CID."""
    vhost = open("/dev/vhost-vsock", "r+b", buffering=0)
    while True:
        cid = random.randint(3, last)
        try:
            fcntl.ioctl(vhost, VHOST_VSOCK_SET_GUEST_CID, struct.pack("Q", cid))
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise
            continue
        if not lockdown.in_use(cid):
            return vhost, cid


def spawner(lock, children):
    def spawn(arguments, fds=(), lock_down=None, daemon_of=None, qrexec_of=None,
              passt_of=None, guid_of=None, cookie=None, outlives=False, **options):
        """lock_down is the CID of the qube whose QEMU this is, daemon_of the CID of the
        qube whose QubesDB daemon this is, qrexec_of the same for qrexec-daemon, passt_of
        for passt, guid_of for qubes-guid, which gets the cookie. One that outlives the runner must end by itself then."""
        runner = os.getpid()
        if lock_down is not None:
            options.update(lockdown.identity(lock_down))
        if daemon_of is not None:
            options.update(lockdown.daemon_identity(daemon_of))
        if qrexec_of is not None:
            options.update(lockdown.qrexec_identity(qrexec_of))
        if passt_of is not None:
            options.update(lockdown.passt_identity(passt_of))

        def tie():
            """Have the kernel kill this child when the runner ends in any way."""
            if guid_of is not None:  # a change of user would undo the next call
                lockdown.become_guid(guid_of, cookie)
            failed = libc.prctl(PR_SET_PDEATHSIG, ctypes.c_ulong(0 if outlives else signal.SIGKILL))
            if failed or os.getppid() != runner:  # or it ended before that call
                os._exit(126)
            if lock_down is not None:
                lockdown.apply()
            if (daemon_of, qrexec_of, passt_of, guid_of) != (None,) * 4:
                lockdown.apply_to_daemon()

        children.append(subprocess.Popen(
            arguments, pass_fds=(lock.fileno(), *fds), preexec_fn=tie,
            start_new_session=True, **{"stdin": subprocess.DEVNULL, **options}))
        return children[-1]
    return spawn


def find_qubesdb():
    """Without systemd support the daemon leaves the runner, and nothing would stop it."""
    program = shutil.which("qubesdb-daemon")
    if not program:
        raise Refused("qubesdb-daemon is not in PATH")
    if b"NOTIFY_SOCKET" not in pathlib.Path(program).read_bytes():
        raise Refused(f"{program} was built without systemd support")
    return program


def start_qubesdb(spawn, program, name, cid, errors=None):
    """Start the daemon. With NOTIFY_SOCKET it stays our child and says when it is ready."""
    files = f"{lockdown.SOCKETS}/qubesdb.{name}"
    path = f"{files}.notify"
    # A killed daemon leaves its files. The next one has another user and can't remove them.
    for old in f"{files}.sock", f"{files}.ro.sock", f"{files}.pid", path:
        pathlib.Path(old).unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
        notify.bind(path)
        os.chmod(path, 0o600)
        os.chown(path, lockdown.FIRST_DAEMON + cid, -1)
        notify.settimeout(10)
        # By default every daemon could write to the settings of every other.
        daemon = spawn([program, "--rw-socket-perms=600", str(cid), name], daemon_of=cid,
                       env={**os.environ, "NOTIFY_SOCKET": path}, stderr=errors)
        if notify.recv(100) != b"READY=1":
            raise Refused("QubesDB did not start")
    os.unlink(path)
    return daemon


def qrexec_environment():
    """Nothing else of ours reaches qrexec: other variables could name rules or services."""
    return {key: os.environ[key] for key in ("PATH", "LD_LIBRARY_PATH") if key in os.environ}


def start_qrexec(spawn, program, name, cid, errors=None):
    """Without a rule file, qrexec_policy.py refuses every call of the qube. The daemon and
    that program report to errors, by default our own error output."""
    policy = pathlib.Path(__file__).resolve().with_name("qrexec_policy.py")
    return spawn([program, "--direct", f"--socket-dir={lockdown.prepare_qrexec(name, cid)}",
                  f"--policy-program={policy}", f"--uuid={uuid.uuid4()}", str(cid), name, "user"],
                 qrexec_of=cid, stderr=errors,
                 # By default it gives up when Fedora needs over a minute.
                 env={**qrexec_environment(), "QREXEC_STARTUP_NOWAIT": "1",
                      # The default starts with a directory in /run/qubes. This user cannot
                      # enter that, and then no service starts. QubesDB daemons can write there.
                      "QUBES_RPC_CONFIG_PATH":
                          "/usr/local/etc/qubes/rpc-config:/etc/qubes/rpc-config"})


def run(name, settings, console):
    children, files, windows, signals = [], None, None, None
    cards, connection, desktop, start = (None, None), None, None, None
    result, clean = None, True
    program, zone = find_qubesdb(), host_zone()
    screen = guid.find() if settings.get("windows") else None
    keyboard = host_keyboard() if settings.get("windows") else None
    qrexec = shutil.which("qrexec-daemon")
    if "private" in settings and not qrexec:
        raise Refused("qrexec-daemon is not in PATH")
    for number in STOP_SIGNALS:
        signal.signal(number, signal.default_int_handler)
    spawn = spawner(take_lock(name), children)
    # Every runner holds this while it needs the directory of the sockets.
    sockets = open(f"{STATE}/.sockets", "w")
    fcntl.flock(sockets, fcntl.LOCK_SH)
    lockdown.prepare_sockets()
    outputs = [held_lines.HeldLines(held_lines.QUBESDB), held_lines.HeldLines(held_lines.QREXEC)]
    try:
        held_lines.read_at_once(outputs)
        # It stays open, so the CID is ours until the daemon has ended.
        vhost, cid = claim_cid(guid.LAST_CID) if settings.get("windows") else claim_cid()
        if settings.get("network"):
            programs, cards = network.find(cid), socket.socketpair()
        if "private" in settings:
            files = disks.open_all(settings)
            if disks.needs_recovery(files["private"]):
                qemu.say("the private disk was not stopped cleanly the last time")
        if settings.get("windows"):
            windows = window_memory.create(settings.get("window_memory", window_memory.DEFAULT),
                                           lockdown.identity(cid)["group"])
        _, resume, wait = qemu.start(
            functools.partial(spawn, lock_down=cid), settings, vhost, cid, console, files,
            windows, cards[0], name, outputs)
        daemons = {"QubesDB": start_qubesdb(spawn, program, name, cid, outputs[0].end)}
        if spawn(["qubesdb-cmd", "-c", "write", "-d", name,
                  *itertools.chain(*qube_settings(name, zone, keyboard).items()),
                  *(itertools.chain(*network.SETTINGS.items()) if cards[0] else ())]).wait(10):
            raise Refused("could not write the settings to QubesDB")
        if cards[0]:
            connection = network.Connection(spawn, programs, cid, cards[1])
            for card in cards:  # when QEMU ends, passt must notice it
                card.close()
        if windows:
            desktop = guid.Windows(spawn, screen, name, settings["label"], cid, windows, console)
        if files:
            daemons["qrexec-daemon"] = start_qrexec(spawn, qrexec, name, cid, outputs[1].end)
            # From here on the VM has something to lose.
            signals, start = [], startup.Startup(name)

            def asked(number, _frame):
                signals.append(time.monotonic())
                if number == signal.SIGINT:
                    start.interrupts.append(signals[-1])
            for number in STOP_SIGNALS:
                signal.signal(number, asked)
        resume()
        held_lines.stop_reading_at_once()
        qemu.say(f"{name} is running with CID {cid}", 1)
        result = wait(daemons, signals, connection, desktop, start)
        if desktop and desktop.told and not desktop.connected:
            return f"{result}. {guid.advice(name, settings)}"
        return result
    finally:
        held_lines.stop_reading_at_once()
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        # The VM first, and the firewall rule after passt.
        for child in children[:1] + children[:0:-1]:
            child.send_signal(signal.SIGKILL if child is children[0] else signal.SIGTERM)
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if files:
            lockdown.remove_qrexec(name)
            try:
                clean = not disks.needs_recovery(files["private"])
                if not clean:
                    qemu.say("the private disk was not stopped cleanly")
            except (OSError, IndexError) as error:  # this must not hide how the qube ended
                clean = False
                qemu.say(f"the private disk can no longer be read: {error}")
        for output in outputs:
            output.finish(failed=result != 0 or not clean)
        with sockets, contextlib.suppress(OSError):  # another runner still needs it
            fcntl.flock(sockets, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lockdown.remove_sockets()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", metavar="FILE", help="settings of the qube, in JSON")
    parser.add_argument("--console", metavar="LOG", default=os.devnull,
                        help="write the VM's console to this file; do not trust its content")
    options = parser.parse_args()
    try:
        name = check_name(os.path.basename(options.file))
        with open(options.console, "ab") as console:
            settings = read_settings(options.file)
            return run(name, settings, console)
    except guid.NoWindows as error:
        return f"{name} was not started: {error}. {guid.advice(name, settings)}"
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return f"not started or stopped early: {error}"
    except KeyboardInterrupt:
        return 1


if __name__ == "__main__":
    ENDED = main()
    if isinstance(ENDED, str):  # sys.exit() would write it, and could wait for the terminal
        qemu.say(ENDED)
        ENDED = 1
    qemu.finish()
    sys.exit(ENDED)
