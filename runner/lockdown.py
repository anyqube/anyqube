# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes rights away from the QEMU of a qube before it starts. See docs/design.md."""
import ctypes
import grp
import pathlib
import re
import struct

FIRST_USER = 0x70000000
PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 22, 2
PR_SET_NO_NEW_PRIVS = 38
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


def in_use(cid):
    """Whether a process has the user of this CID. A hijacked QEMU can give its CID back and
    live on. The next qube with that CID would have the same user and be open to it."""
    for status in pathlib.Path("/proc").glob("[0-9]*/status"):
        try:
            users = re.search(r"^Uid:(.*)$", status.read_text(errors="replace"), re.MULTILINE)
        except (FileNotFoundError, ProcessLookupError):  # it has ended
            continue
        if str(FIRST_USER + cid) in users[1].split():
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
