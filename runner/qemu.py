# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts a VM with QEMU. Nothing else in the runner knows about QEMU."""
import json
import socket

# QEMU's own seccomp filter. QEMU ends if it cannot set it.
SANDBOX = ["-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
# A kernel panic also resets the VM.
ENDS = {"guest-shutdown": 0, "guest-reset": "the VM crashed or restarted"}


def start(spawn, settings, vhost, cid, console):
    """Start a paused VM. The open device vhost already has the CID.

    spawn(arguments, fds, ...) starts a child process that inherits fds.
    Returns the process, a function that lets the VM run, and one that waits for its end
    and returns 0 if the VM powered itself off, or else what happened."""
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
            "-append", "console=ttyS0 panic=-1 quiet", *SANDBOX,
        ], (theirs.fileno(), vhost.fileno()), stdout=console)

    control = ours.makefile("rw")

    def resume():
        ours.settimeout(10)
        for command in "qmp_capabilities", "cont":
            control.write(json.dumps({"execute": command}) + "\n")
            control.flush()
            reply = {}
            while "return" not in reply:  # skip the greeting and events
                reply = json.loads(control.readline() or '{"error": "QEMU ended"}')
                if "error" in reply:
                    raise OSError(f"QEMU refused {command}: {reply['error']}")

    def wait():
        ours.settimeout(None)
        reason = None
        for line in control:  # until QEMU ends
            message = json.loads(line)
            if message.get("event") == "SHUTDOWN":
                reason = message["data"]["reason"]
        return ENDS.get(reason, "the VM or its QubesDB was stopped")

    return process, resume, wait
