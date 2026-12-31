# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes rights away from the QEMU and the daemons of a qube before they start.
See docs/design.md."""
import contextlib
import ctypes
import grp
import os
import pathlib
import re
import shutil
import stat
import struct

FIRST_USER = 0x70000000
FIRST_DAEMON = 0x70010000  # also the group that all daemons share: no qube has CID 0
FIRST_QREXEC = 0x70020000
FIRST_PASST = 0x70030000
FIRST_GUID = 0x70040000
SOCKETS = "/var/run/qubes"  # fixed in QubesDB
PRIVATE = "/run/qubes"  # the same place; each qubes-guid has its own there
COOKIE = f"{PRIVATE}/cookie"
ZENITY = "/usr/bin/zenity"
QREXEC = "/run/anyqube-qrexec"  # one directory per running qube
PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 22, 2
PR_SET_NO_NEW_PRIVS = 38
MS_NOSUID, MS_NODEV, MS_NOEXEC, MS_BIND = 2, 4, 8, 4096
MS_REC, MS_SLAVE = 1 << 14, 1 << 19
# Numbers of x86-64. QEMU inherits its only socket, so it never needs a new one.
REFUSED = 41, 53, 425  # socket, socketpair, io_uring_setup
AUDIT_ARCH_X86_64, X32_BIT = 0xC000003E, 0x40000000
KILL, EPERM, ALLOW = 0x80000000, 0x00050001, 0x7FFF0000
LOAD, IF_EQUAL, IF_AT_LEAST, RETURN = 0x20, 0x15, 0x35, 0x06  # BPF instructions
libc = ctypes.CDLL(None, use_errno=True)


def socket_filter():
    """A seccomp program. Each instruction: code, skip if true, skip if false, value."""
    program = [
        (LOAD, 0, 0, 4),  # the architecture
        (IF_EQUAL, 1, 0, AUDIT_ARCH_X86_64), (RETURN, 0, 0, KILL),
        (LOAD, 0, 0, 0),  # the number of the system call
        # x32 calls have the same architecture but other numbers.
        (IF_AT_LEAST, 0, 1, X32_BIT), (RETURN, 0, 0, KILL),
    ]
    for number in REFUSED:
        program += [(IF_EQUAL, 0, 1, number), (RETURN, 0, 0, EPERM)]
    program.append((RETURN, 0, 0, ALLOW))
    return b"".join(struct.pack("=HBBI", *line) for line in program)


def identity(cid):
    """Options for Popen: a user and group of its own, and no other group than kvm."""
    try:
        kvm = grp.getgrnam("kvm").gr_gid  # QEMU opens /dev/kvm itself
    except KeyError:
        raise OSError("this computer has no group kvm") from None
    return {"user": FIRST_USER + cid, "group": FIRST_USER + cid, "extra_groups": [kvm]}


def daemon_identity(cid):
    """Options for Popen: a user and group of its own, and the group that may use SOCKETS."""
    return {"user": FIRST_DAEMON + cid, "group": FIRST_DAEMON + cid,
            "extra_groups": [FIRST_DAEMON]}


def qrexec_identity(cid):
    """Options for Popen: a user and group of its own, and no other group."""
    return {"user": FIRST_QREXEC + cid, "group": FIRST_QREXEC + cid, "extra_groups": []}


def passt_identity(cid):
    """Options for Popen: a user and group of its own, and no other group. The firewall rule
    of the qube holds for this user."""
    return {"user": FIRST_PASST + cid, "group": FIRST_PASST + cid, "extra_groups": []}


def mount(source, target, kind, flags, options=None):
    words = [word and word.encode() for word in (source, target, kind)]
    if libc.mount(*words, ctypes.c_ulong(flags), options and options.encode()):
        raise OSError(ctypes.get_errno(), f"cannot mount {target}")


def become_guid(cid, cookie):
    """Runs in the child, before qubes-guid. Gives it an empty /run/qubes that nobody else sees,
    then gives up root and puts the cookie there. All of that is gone when the process ends."""
    user = FIRST_GUID + cid
    os.unshare(os.CLONE_NEWNS)
    # "slave": the owner can still eject a USB stick while the qube runs.
    mount(None, "/", None, MS_REC | MS_SLAVE)
    mount("tmpfs", PRIVATE, "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC,
          f"mode=700,uid={user},gid={user},size=1m")
    # qubes-guid would ask what to do about some wrong values, and its windows would freeze.
    if os.path.exists(ZENITY):
        mount("/dev/null", ZENITY, None, MS_BIND)
    os.setgroups([])
    os.setresgid(user, user, user)
    os.setresuid(user, user, user)
    with open(os.open(COOKIE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as file:
        file.write(cookie)


def prepare_qrexec(name, cid):
    """A new directory that only the qrexec-daemon of this qube can enter. It cannot be
    /var/run/qubes: qrexec lets everyone who can enter the directory use its socket."""
    os.makedirs(QREXEC, exist_ok=True)
    os.chmod(QREXEC, 0o711)
    folder = f"{QREXEC}/{name}"
    remove_qrexec(name)
    os.mkdir(folder, 0o700)
    os.chown(folder, FIRST_QREXEC + cid, FIRST_QREXEC + cid)
    return folder


def remove_qrexec(name):
    shutil.rmtree(f"{QREXEC}/{name}", ignore_errors=True)


def become_qrexec(user):
    """Give up root for good and become the user of a running qrexec-daemon."""
    if not FIRST_QREXEC < user < FIRST_QREXEC + 65536:
        raise OSError("the qube is still starting")
    os.setgroups([])
    os.setresgid(user, user, user)
    os.setresuid(user, user, user)
    prctl(PR_SET_NO_NEW_PRIVS, 1)


def prepare_sockets(path=SOCKETS):
    """Let only root and the daemons enter. The sticky bit keeps a daemon from the files of
    others. A directory that something else uses, as on a Qubes computer, stays as it is."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        names = os.listdir(folder)  # before fstat: another runner may be doing the same
        found = os.fstat(folder)
        ready = (found.st_uid, found.st_gid, stat.S_IMODE(found.st_mode)) == (
            0, FIRST_DAEMON, 0o1770)
        if not ready and set(names) - {"policy.sock"}:
            raise OSError(f"{path} is in use by something else")
        # qrexec-daemon asks this socket before our own rule program. A file of root keeps
        # the name taken, and connecting to it fails. It must exist before any daemon does.
        try:
            os.close(os.open("policy.sock", os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder))
        except FileExistsError:
            taken = os.stat("policy.sock", dir_fd=folder, follow_symlinks=False)
            if taken.st_uid != 0 or not stat.S_ISREG(taken.st_mode):
                raise OSError(f"{path}/policy.sock is not our placeholder") from None
        if not ready:
            os.fchown(folder, 0, FIRST_DAEMON)
            os.fchmod(folder, 0o1770)
    finally:
        os.close(folder)


def remove_sockets(path=SOCKETS):
    """Remove the directory if nothing of a daemon is left in it. Only for the last runner.
    While it exists, our tests take this computer for one with Qubes OS and do not run."""
    found = os.lstat(path)
    if (found.st_uid, found.st_gid, stat.S_IMODE(found.st_mode)) != (
            0, FIRST_DAEMON, 0o1770) or os.listdir(path) != ["policy.sock"]:
        return
    os.unlink(f"{path}/policy.sock")
    with contextlib.suppress(OSError):  # in our tests it is a mount
        os.rmdir(path)


def in_use(cid):
    """Whether a process has a user of this CID. A hijacked QEMU can give its CID back and
    live on. The next qube with that CID would have the same user and be open to it.
    A killed runner leaves the directory of its qrexec-daemon. Another qube with that user
    could enter it, and would then get the commands for the qube that was killed."""
    ours = {str(first + cid) for first in (
        FIRST_USER, FIRST_DAEMON, FIRST_QREXEC, FIRST_PASST, FIRST_GUID)}
    for folder in pathlib.Path(QREXEC).glob("*"):
        try:
            if folder.lstat().st_uid == FIRST_QREXEC + cid:
                return True
        except FileNotFoundError:  # its qube has ended
            continue
    for status in pathlib.Path("/proc").glob("[0-9]*/status"):
        try:
            users = re.search(r"^Uid:(.*)$", status.read_text(errors="replace"), re.MULTILINE)
        except (FileNotFoundError, ProcessLookupError):  # it has ended
            continue
        if ours & set(users[1].split()):
            return True
    return False


def prctl(option, *values):
    if libc.prctl(option, *map(ctypes.c_ulong, (*values, 0, 0, 0, 0)[:4])):
        raise OSError(ctypes.get_errno(), f"prctl {option} failed")


def apply():
    """Runs in the child, before QEMU. An exception here means that QEMU does not start."""
    program = socket_filter()
    memory = ctypes.create_string_buffer(program)
    header = ctypes.create_string_buffer(  # struct sock_fprog: length and address
        struct.pack("@HP", len(program) // 8, ctypes.addressof(memory)))
    prctl(PR_SET_NO_NEW_PRIVS, 1)
    prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.addressof(header))


def apply_to_daemon():
    """The same for both daemons, passt and qubes-guid. They need sockets, so they get no filter."""
    prctl(PR_SET_NO_NEW_PRIVS, 1)
