#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Says which packages of Ubuntu are missing, and how to get them. "make" runs this first, and
./bin/anyqube start uses it. The guide in README.md names the same packages."""
import os
import pathlib
import shutil
import sys

KVM = pathlib.Path("/dev/kvm")
HEADERS = pathlib.Path("/usr/include")
SYSTEM = "/usr/local/sbin:/usr/sbin:/sbin"  # a user may not have these in PATH, but root has
# What a qube needs while it runs: a program of each package.
TO_START = {"qemu-system-x86": "qemu-system-x86_64", "passt": "passt", "nftables": "nft",
            "tmux": "tmux"}
# What "make" needs too: a program, or a file for the C compiler.
TO_BUILD = {
    "make": "make", "gcc": "gcc", "git": "git", "curl": "curl", "cpio": "cpio", "rpm": "rpmkeys",
    "kmod": "depmod", "e2fsprogs": "debugfs", "pkg-config": "pkg-config", "libc6-dev": "stdio.h",
    "libsystemd-dev": "systemd/sd-daemon.h", "libx11-dev": "X11/Xlib.h",
    "libx11-xcb-dev": "X11/Xlib-xcb.h", "libxext-dev": "X11/extensions/Xext.h",
    "libxcb1-dev": "xcb/xcb.h", "libxcb-shm0-dev": "xcb/shm.h", "libxcb-util-dev": "xcb/xcb_aux.h",
    "libpng-dev": "png.h", "libnotify-dev": "libnotify/notify.h", "libconfig-dev": "libconfig.h"}


def missing(needed):
    """What to do about packages that are not there, or None."""
    path = f"{os.environ.get('PATH', os.defpath)}:{SYSTEM}"
    names = [name for name, what in needed.items()
             if not ((HEADERS / what).exists() if what.endswith(".h")
                     else shutil.which(what, path=path))]
    return names and (f"these packages of Ubuntu are missing: {', '.join(names)}. "
                      f"Install them, then try again: sudo apt install {' '.join(names)}") or None


def no_kvm():
    """What to do if this computer cannot run a qube, or None."""
    return None if KVM.exists() else (
        f"a qube needs KVM, but {KVM} is missing. Switch on virtualization in the settings of the "
        "firmware (BIOS or UEFI) of this computer, where it is called VT-x, AMD-V or SVM. If this "
        "Ubuntu is itself a virtual machine, nested virtualization must be on for it")


if __name__ == "__main__":
    if problem := missing({**TO_BUILD, **TO_START}):
        sys.exit(f"Anyqube cannot be built: {problem}")
