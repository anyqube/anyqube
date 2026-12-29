# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts the tiny VM with the runner and ends it in every way. Called by run.sh."""
import json
import os
import signal
import subprocess
import sys
import time
from unittest import mock

sys.path.insert(0, "runner")
import run  # noqa: E402

NAME = "test-qube"
FILE = f"/run/{NAME}"
CONSOLE = "/run/console.log"
PROGRAMS = {"qemu-system-x86_64": "vm", "qubesdb-daemon": "daemon", "run.py": "runner"}


def check(what, ok):
    print("ok:" if ok else "FAIL:", what)
    if not ok:
        subprocess.run(["tail", "-n", "40", CONSOLE], check=False)
        sys.exit(1)  # ends the namespace, and everything in it


def wait_for(condition, seconds):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def processes():
    """Every live VM, daemon and runner here: {kind: (process ID, arguments)}"""
    found = {}
    for line in subprocess.check_output(["ps", "-eww", "-o", "pid=,args="], text=True).splitlines():
        pid, *arguments = line.split()
        for name in PROGRAMS.keys() & map(os.path.basename, arguments[:2]):  # dead: [name]
            found[PROGRAMS[name]] = (int(pid), arguments)
    return found


def qubesdb(command, *arguments):
    return subprocess.run(["qubesdb-cmd", "-c", command, "-d", NAME, *arguments], timeout=10,
                          capture_output=True, text=True, check=False).stdout.strip()


def start(file=FILE, **options):
    return subprocess.Popen(["runner/run.py", "--console", CONSOLE, file], **options)


def refused(what, file, reason):
    before = processes()
    runner = start(file, stderr=subprocess.PIPE, text=True)
    error = runner.communicate(timeout=20)[1]
    check(f"refused: {what}", runner.returncode == 1 and reason in error)
    check("  and nothing else started or ended", processes() == before)


def write_file(path, **extra):
    with open(path, "w", encoding="utf-8") as file:
        json.dump({"version": 1, "memory": 256, "kernel": "/mnt/build/vmlinuz",
                   "initrd": "/mnt/build/runner-initramfs.cpio", **extra}, file)


def end(how, runner, kind=None, number=signal.SIGKILL):
    before = processes()
    check(f"{how}: all three run before", len(before) == 3)
    os.kill(before[kind][0], number) if kind else qubesdb("write", "/stop", "1")
    began = time.monotonic()
    gone = wait_for(lambda: not processes(), 10)
    check(f"{how}: nothing is left after {time.monotonic() - began:.1f} seconds", gone)
    return runner.wait(5)


def running():
    runner = start()
    check("the VM read its name from QubesDB",
          wait_for(lambda: qubesdb("read", "/seen") == NAME, 60))
    return runner


write_file(FILE)
write_file("/run/bad name")
write_file("/run/unknown", colour="red")
refused("a bad qube name", "/run/bad name", "bad qube name")
refused("an unknown key", "/run/unknown", "colour")
check("  and no lock was made", not os.path.exists("/run/anyqube"))

# A daemon that needs 5 seconds to start: the VM must not run before it is ready.
os.mkdir("/run/slow")
real = subprocess.check_output(["which", "qubesdb-daemon"], text=True).strip()
with open("/run/slow/qubesdb-daemon", "w", encoding="utf-8") as script:
    script.write(f'#!/bin/sh\nsleep 5\nexec {real} "$@"\n')
os.chmod("/run/slow/qubesdb-daemon", 0o755)
slow = start(env={**os.environ, "PATH": "/run/slow:" + os.environ["PATH"]})
check("a VM waits for a slow daemon", wait_for(lambda: "vm" in processes(), 5))
time.sleep(4)
check("  and has not run yet", os.path.getsize(CONSOLE) == 0)
check("  and runs afterwards", wait_for(lambda: qubesdb("read", "/seen") == NAME, 60))

refused("a second start of a running qube", FILE, "already running")
cid = int(processes()["daemon"][1][1])
with mock.patch("random.randint", side_effect=[cid, cid, cid - 1 if cid > 3 else 4]) as pick:
    check("a CID in use is not taken again", run.claim_cid()[1] != cid and pick.call_count == 3)
check("the runner reports success", end("the VM shuts down", slow) == 0)

end("QEMU is killed", running(), "vm")
end("the runner is killed", running(), "runner")
end("the daemon is killed", running(), "daemon")
end("the runner is asked to stop", running(), "runner", signal.SIGTERM)

for step in range(12):
    runner = start(stdout=subprocess.PIPE)
    time.sleep(step / 50)
    runner.kill()
    when = "after" if runner.communicate()[0] else "during"
    check(f"killed {when} its start: nothing is left", wait_for(lambda: not processes(), 10))
end("after all that", running(), "runner", signal.SIGTERM)
check("the CID is not in the file", "cid" not in open(FILE, encoding="utf-8").read())
