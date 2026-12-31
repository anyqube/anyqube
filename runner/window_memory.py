# SPDX-License-Identifier: GPL-2.0-or-later
"""Makes the memory for the pictures of a qube's windows. The qube and the host share it.
QEMU offers it as a virtual memory module, and Linux in the qube as /dev/dax0.0. See
docs/design.md."""
import fcntl
import os
import secrets
import struct

MB = 1 << 20
START = 2 * MB  # of the module's memory, before the part that the VM sees as /dev/dax0.0
SIZES, DEFAULT = range(64, 4092 + 1, 2), 512  # in MB; an offset in X has 32 bits
SEALS = fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL


def dax_header(size):
    """Tells Linux to offer the module as /dev/dax0.0 with this size in bytes. It is "struct
    nd_pfn_sb" in Linux' drivers/nvdimm/pfn.h, and belongs 4096 bytes after the start of the
    module."""
    page = 4096
    head = struct.pack("<16s16s16sIHHQQIIIIIH", b"NVDIMM_DAX_INFO", secrets.token_bytes(16),
                       bytes(16),  # the parent has no name
                       0, 1, 4,  # flags, version 1.4
                       START, size // page,
                       1,  # Linux keeps its notes about the pages in normal memory
                       0, 0, 2 * MB,  # nothing unused at the start and end; alignment
                       page, 64).ljust(page - 8, b"\0")
    low = high = 0  # Fletcher's checksum; the field itself counts as zero
    for (word,) in struct.iter_unpack("<I", head + bytes(8)):
        low = (low + word) % 2**32
        high = (high + low) % 2**32
    return head + struct.pack("<II", low, high)


def create(size, group):
    """New memory with this size in MB. It has no name, so it is gone when the runner and QEMU
    have ended. It belongs to root: QEMU, with this group, may use it but not give it away."""
    file = open(os.memfd_create("anyqube-windows", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING),
                "r+b", buffering=0)
    os.fchmod(file.fileno(), 0o660)
    os.fchown(file.fileno(), -1, group)
    file.truncate(START + size * MB)
    os.pwrite(file.fileno(), dax_header(size * MB), 4096)
    # A host program would crash if QEMU could take away memory that it reads.
    fcntl.fcntl(file, fcntl.F_ADD_SEALS, SEALS)
    return file


def options(file, memory):
    """Arguments for QEMU, first the value of -m for a VM with this much memory in MB."""
    size = os.fstat(file.fileno()).st_size
    return f"{memory},slots=1,maxmem={memory + size // MB}M", [
        "-object", f"memory-backend-file,id=windows,mem-path=/proc/self/fd/{file.fileno()},"
        f"size={size},align=2M,share=on", "-device", "nvdimm,memdev=windows"]
