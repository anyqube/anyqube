# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts a VM with QEMU. Nothing else in the runner knows about QEMU."""
import json
import socket


def start(spawn, settings, vhost, cid, console):
    """Start a paused VM. The open device vhost already has the CID.

    spawn(arguments, fds, ...) starts a child process that inherits fds.
    Returns the process and a function that lets the VM run."""
    ours, theirs = socket.socketpair()
    with theirs:
        process = spawn([
            "qemu-system-x86_64", "-S", "-machine", "q35,accel=kvm", "-cpu", "host",
            "-m", str(settings["memory"]), "-smp", "1", "-nodefaults", "-no-user-config",
            "-no-reboot", "-display", "none", "-nic", "none", "-serial", "stdio",
            "-chardev", f"socket,id=control,fd={theirs.fileno()}",
            "-mon", "chardev=control,mode=control",
            # QEMU sets the CID again. The kernel allows that on the same open device.
            "-device", f"vhost-vsock-pci,guest-cid={cid},vhostfd={vhost.fileno()}",
            "-kernel", settings["kernel"], "-initrd", settings["initrd"],
            "-append", "console=ttyS0 panic=-1 quiet",
        ], (theirs.fileno(), vhost.fileno()), stdout=console)

    def resume():
        ours.settimeout(10)
        with ours, ours.makefile("rw") as control:
            for command in "qmp_capabilities", "cont":
                control.write(json.dumps({"execute": command}) + "\n")
                control.flush()
                reply = {}
                while "return" not in reply:  # skip the greeting and events
                    reply = json.loads(control.readline() or '{"error": "QEMU ended"}')
                    if "error" in reply:
                        raise OSError(f"QEMU refused {command}: {reply['error']}")

    return process, resume
