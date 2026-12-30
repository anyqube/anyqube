# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts qubes with disks. Called by run.sh: "disks" uses the tiny VM, which ignores the
power button, and "fedora" the template. All private disks are fake and made here."""
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time

RUN = pathlib.Path("/run")
DISKS = RUN / "disks"
BUILD = "/mnt/build"
FIX = {"kernel": f"{BUILD}/vmlinuz", "initrd": f"{BUILD}/runner-initramfs.cpio", "memory": 256}


def check(what, ok):
    print("ok:" if ok else "FAIL:", what, flush=True)
    if not ok:
        for log in sorted([*RUN.glob("*.err"), *RUN.glob("*.log")]):
            print(f"== {log}\n" + log.read_text(errors="replace")[-6000:])
        sys.exit(1)  # ends the namespace, and everything in it


def wait_for(condition, seconds=90):
    end = time.monotonic() + seconds
    while not (found := condition()) and time.monotonic() < end:
        time.sleep(0.1)
    return found


def processes(*words):
    """The process IDs of live VMs and daemons whose arguments contain these words."""
    lines = subprocess.check_output(["ps", "-eww", "-o", "pid=,args="], text=True).splitlines()
    return [int(line.split()[0]) for line in lines
            if re.search(r"^ *\d+ \S*(qemu-system-x86_64|qubesdb-daemon) ", line)
            and set(words) <= set(line.split())]


class Qube:
    def __init__(self, name, console=True, **settings):
        self.log = RUN / f"{name}.log"
        self.log.unlink(missing_ok=True)
        (RUN / name).write_text(json.dumps({"version": 1, **FIX, **{
            key: str(value) for key, value in settings.items()}}), encoding="utf-8")
        self.name, self.errors = name, RUN / f"{name}.err"
        with open(self.errors, "wb") as errors:
            self.runner = subprocess.Popen(
                ["runner/run.py", *(["--console", self.log] if console else []), RUN / name],
                stdout=subprocess.DEVNULL, stderr=errors)

    def said(self):
        return self.errors.read_text(encoding="utf-8")

    def ends(self, what, code, text, seconds=100):
        """The runner ends with this code and says this. Its VM and daemon are gone too."""
        began = time.monotonic()
        found = wait_for(lambda: self.runner.poll() is not None, seconds)
        check(f"{self.name}: {what}: exit code {self.runner.returncode} after "
              f"{time.monotonic() - began:.1f} s, {self.said()[-300:]!r}",
              found and self.runner.returncode == code and text in self.said()
              and not processes(self.name))


def new_private(name, size="64M"):
    path = DISKS / f"{name}.img"
    subprocess.run(["template/new-private.sh", path, size], check=True)
    return path


def state(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def needs_recovery(path):
    with open(path, "rb") as file:
        return bool(file.read(2048)[1024 + 0x60] & 4)


def tiny():
    template, private, other = DISKS / "template", new_private("a"), new_private("b")
    template.write_bytes(bytes(1 << 20))
    FIX["modules"] = str(shutil.copy(template, DISKS / "modules"))
    (DISKS / "symlink").symlink_to(private)
    (DISKS / "hardlink").hardlink_to(private)
    no_label = shutil.copy(private, DISKS / "no-label")
    subprocess.run(["e2label", no_label, "other"], check=True)
    (DISKS / "empty").write_bytes(bytes(1 << 20))

    def start():
        qube = Qube("one", private=private, template=template)
        check("the tiny VM runs", wait_for(lambda: qube.runner.poll() is not None or subprocess.run(
            ["qubesdb-cmd", "-c", "read", "-d", "one", "/seen"], capture_output=True,
            check=False).stdout.strip() == b"one") and qube.runner.poll() is None)
        vm, daemon = processes()  # in the order of their start
        for what, process, wanted in ("QEMU", vm, 5), ("the QubesDB daemon", daemon, 0):
            links = [os.readlink(link) for link in pathlib.Path(f"/proc/{process}/fd").iterdir()]
            held = {link for link in links if link.startswith((str(DISKS), "/var/tmp"))}
            check(f"{what} runs without root and holds {len(held)} disks",
                  os.stat(f"/proc/{process}").st_uid != 0 and len(held) == wanted)
        return qube

    def refused(what, reason, **settings):
        before = [(path, state(path)) for path in DISKS.iterdir()], processes()
        Qube("two", **settings).ends(f"refused, {what}", 1, reason, 20)
        check("  and no disk or other qube changed",
              before == ([(path, state(path)) for path in DISKS.iterdir()], processes()))

    one = start()
    one.runner.send_signal(signal.SIGHUP)  # a closed terminal can send both
    one.runner.send_signal(signal.SIGTERM)
    began = time.monotonic()
    for name in "a.img", "symlink", "hardlink":
        refused(f"disk in use, {name}", "in use", private=DISKS / name, template=template)
    refused("template in use as a private disk", "in use", private=other, template=private)
    refused("one file as both disks", "in use", private=other, template=other)
    refused("no label", "label", private=no_label, template=template)
    refused("no file system", "ext4", private=DISKS / "empty", template=template)
    refused("a device", "full path of a file", private="/dev/null", template=template)
    refused("no template", "template", private=other)
    refused("no modules disk", "modules", private=other, template=template, modules="/missing")
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=1G", "tmpfs", "/var/tmp"], check=True)
    refused("little space", "GiB are free", private=other, template=template)
    subprocess.run(["umount", "/var/tmp"], check=True)
    one.ends("a VM that ignores the power button is killed", 1, "within 90 seconds")
    check(f"  after {time.monotonic() - began:.0f} s", 88 < time.monotonic() - began < 100)

    one = start()
    one.runner.send_signal(signal.SIGTERM)
    time.sleep(3)
    check("one signal does not kill the VM", len(processes("one")) == 1 and processes())
    one.runner.send_signal(signal.SIGINT)
    one.ends("a second signal does", 1, "second signal", 10)


def initrd(name, change=lambda etc: None):
    files, path = DISKS / f"{name}-files", DISKS / f"{name}.cpio"
    shutil.copytree("tests/runner/fedora-files", files)
    change(files / "etc")
    subprocess.run(["template/initramfs.sh", path, files], check=True)
    return path


def worked(qube):
    """Waits for the file in /home. Returns what it held before and what it holds now."""
    found = wait_for(lambda: qube.runner.poll() is not None or qube.log.exists() and re.search(
        r"^ANYQUBE-WORK (\S+) (\S+)\s", qube.log.read_text(errors="replace"), re.MULTILINE), 150)
    check(f"{qube.name}: Fedora runs and wrote a file in /home", isinstance(found, re.Match))
    return found.groups()


def fedora():
    FIX.update(kernel=f"{BUILD}/template/vmlinuz", template=f"{BUILD}/template/root.img",
               initrd=str(initrd("good")), memory=2048,
               modules=f"{BUILD}/template/modules.img")
    modules = pathlib.Path(FIX["modules"])
    before = state(modules)
    first, second = new_private("a", "256M"), new_private("b", "256M")
    subprocess.run(["debugfs", "-w", "-f", "-", second], check=True, capture_output=True,
                   input=b"write AGENTS.md lost-file\nclri lost-file\n")

    a, b = Qube("a", private=first), Qube("b", private=second)
    (found, wrote), _ = worked(a), worked(b)
    check("both run at once from one template", found == "nothing" and len(processes()) == 4)
    for qube in a, b:
        check(f"{qube.name}: Fedora loads modules by name, from a read-only place",
              "\nANYQUBE-MODULES loaded read-only\n" in qube.log.read_text(
                  errors="replace").replace("\r", ""))
        lines = qube.log.read_text(errors="replace").replace("\r", "").splitlines()
        check(f"{qube.name}: Fedora reads its name from QubesDB: "
              f"{[line for line in lines if 'ANYQUBE-NAME' in line][:1]}",
              f"ANYQUBE-NAME {qube.name}" in lines)
    check("both use the same modules disk", all(
        str(modules) in map(os.readlink, pathlib.Path(f"/proc/{vm}/fd").iterdir())
        for vm in processes("-nodefaults")))
    check("both disks are in use", needs_recovery(first) and needs_recovery(second))
    check(f"the owner sees the repair: {b.said()!r}", re.search(
        "the VM says: fsck.ext4: .*lost-file", b.said()) and "has been repaired" in b.said())
    a.runner.send_signal(signal.SIGTERM)
    b.runner.send_signal(signal.SIGINT)
    a.ends("SIGTERM", 0, "stopping")
    b.ends("Ctrl-C", 0, "stopping")
    check("both disks were stopped cleanly", not (
        needs_recovery(first) or needs_recovery(second) or "not stopped" in a.said() + b.said()))

    a, b = Qube("a", private=first), Qube("b", private=second)
    check("the file in /home survived", worked(a)[0] == wrote)
    worked(b)
    b.runner.kill()
    check("the runner is killed: nothing is left", wait_for(lambda: len(processes()) == 2, 10))
    os.kill(processes("a")[-1], signal.SIGKILL)
    a.ends("its QubesDB daemon died", 1, "stopped cleanly because its QubesDB ended")
    check("  and the disk was stopped cleanly", not needs_recovery(first))

    def no_rw(etc):
        (etc / "fstab").write_text("/dev/mapper/dmroot / ext4 defaults 1 1\n", encoding="utf-8")

    def no_script(etc):
        (etc / "anyqube-private.sh").write_text("exit 1\n", encoding="utf-8")

    b = Qube("b", private=second)
    check("an unclean stop is reported at the next start", wait_for(
        lambda: "not stopped cleanly the last time" in b.said(), 10))
    b.runner.kill()
    wait_for(lambda: not processes(), 10)
    says = "the VM says: /rw is not on the private disk"
    third = new_private("c", "256M")
    for qube, what, text in [  # all three run at the same time
            (Qube("log", private=first, initrd=initrd("no-rw", no_rw)), "/rw is temporary", says),
            (Qube("nolog", console=False, private=second, initrd=DISKS / "no-rw.cpio"),
             "/rw is temporary, no console file", says),
            (Qube("script", private=third, initrd=initrd("no-script", no_script)),
             "anyqube-private.sh cannot run", "")]:
        qube.ends(what, 1, text)
    check("the modules disk is unchanged", state(modules) == before)


DISKS.mkdir()
temporary = set(os.listdir("/var/tmp"))
{"disks": tiny, "fedora": fedora}[sys.argv[1]]()
left = processes(), set(os.listdir("/var/tmp")) - temporary
check(f"nothing is left: {left}", not any(left))
print("PASS")
