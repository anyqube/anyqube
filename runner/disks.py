# SPDX-License-Identifier: GPL-2.0-or-later
"""Opens, checks and locks the disks of a qube. Never mounts one. See docs/design.md."""
import fcntl
import os
import pathlib
import stat
import subprocess
import tempfile
import time

WAIT = 5  # seconds for the QEMU of a killed runner to let go of the private disk
LABEL = b"anyqube-private\0"
TEMPORARY = "/var/tmp"
SIZES = {"layer": 10 << 30, "swap": 1 << 30}  # sparse, so they need space only when used
MIN_FREE = 2 << 30
KERNEL_OPTIONS = pathlib.Path(__file__).resolve().parents[1] / "template/kernel-options"


class InUse(ValueError):
    """Another process has the lock on this file."""


def open_locked(path, mode, lock):
    """The lock is on the file itself, so it also holds for every link to it. QEMU inherits
    the open file, so the lock ends only when both the runner and QEMU have ended."""
    file = open(path, mode, buffering=0, opener=lambda p, f: os.open(p, f | os.O_NONBLOCK))
    if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
        raise ValueError(f"{path}: not a regular file")
    try:
        fcntl.flock(file, lock | fcntl.LOCK_NB)
    except BlockingIOError:
        raise InUse(f"{path} is already in use") from None
    return file


def wait_for_lock(path, mode, lock):
    """After its runner was killed, QEMU still has the disk for a moment, and it can let go of the
    lock on the name of the qube before that. So a new start waits for both."""
    end = time.monotonic() + WAIT
    while True:
        try:
            return open_locked(path, mode, lock)
        except InUse:
            if time.monotonic() >= end:
                raise
            time.sleep(0.1)


def header(private):
    """The ext4 superblock, which starts at byte 1024."""
    return os.pread(private.fileno(), 1024, 1024)


def needs_recovery(private):
    """Whether ext4 says that the disk was not stopped cleanly."""
    return bool(header(private)[0x60] & 4)


def open_all(settings):
    """All files that QEMU gets, by name. The files must exist and be regular ones."""
    private = wait_for_lock(settings["private"], "r+b", fcntl.LOCK_EX)
    found = header(private)
    if len(found) != 1024 or found[0x38:0x3A] != b"\x53\xEF":
        raise ValueError(f"{settings['private']} has no ext4 file system")
    if found[0x78:0x88] != LABEL:
        raise ValueError(f"{settings['private']} does not have the label anyqube-private")
    files = {"private": private,
             "root": open_locked(settings["template"], "rb", fcntl.LOCK_SH),
             "modules": open_locked(settings["modules"], "rb", fcntl.LOCK_SH),
             "kernel": open(settings["kernel"], "rb"), "initrd": open(settings["initrd"], "rb")}
    space = os.statvfs(TEMPORARY)
    if space.f_bavail * space.f_frsize < MIN_FREE:
        raise ValueError(f"less than {MIN_FREE >> 30} GiB are free in {TEMPORARY}")
    for name, size in SIZES.items():  # these files have no name, so nothing can be left
        files[name] = tempfile.TemporaryFile(dir=TEMPORARY, buffering=0)
        files[name].truncate(size)
    swap = files["swap"].fileno()
    subprocess.run(["mkswap", f"/proc/self/fd/{swap}"], pass_fds=[swap], check=True,
                   capture_output=True)
    return files


def kernel_options():
    lines = KERNEL_OPTIONS.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if not line.startswith("#")]
