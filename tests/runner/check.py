# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts the tiny VM with the runner and ends it in every way. Called by run.sh."""
import errno
import fcntl
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import time
from unittest import mock

sys.path.insert(0, "runner")
import lockdown  # noqa: E402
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


def start(file=FILE, program="runner/run.py", **options):
    return subprocess.Popen([program, "--console", CONSOLE, file], **options)


def refused(what, file, reason, **options):
    before = processes()
    runner = start(file, stderr=subprocess.PIPE, text=True, **options)
    error = runner.communicate(timeout=20)[1]
    check(f"refused: {what}: {error.strip()}", runner.returncode == 1 and reason in error)
    check("  and nothing else started or ended", processes() == before)


def with_program(name, content, program="qubesdb-daemon"):
    """An environment in which this program has this content."""
    os.mkdir(f"/run/{name}")
    with open(f"/run/{name}/{program}", "wb") as file:
        file.write(content)
    os.chmod(f"/run/{name}/{program}", 0o755)
    return {**os.environ, "PATH": f"/run/{name}:" + os.environ["PATH"]}


def write_file(path, **extra):
    with open(path, "w", encoding="utf-8") as file:
        json.dump({"version": 1, "memory": 256, "kernel": "/mnt/build/vmlinuz",
                   "initrd": "/mnt/build/runner-initramfs.cpio", **extra}, file)


def end(how, runner, kind=None, number=signal.SIGKILL, stop="off"):
    before = processes()
    check(f"{how}: all three run before", len(before) == 3)
    os.kill(before[kind][0], number) if kind else qubesdb("write", "/stop", stop)
    began = time.monotonic()
    gone = wait_for(lambda: not processes(), 10)
    check(f"{how}: nothing is left after {time.monotonic() - began:.1f} seconds", gone)
    return runner.wait(5)


def changed(name, code):
    """A runner whose modules were changed by this code. The real one has no such option."""
    with_program(name, f"""#!/usr/bin/env python3
import sys
sys.path.insert(0, "/mnt/runner")
import runpy, ctypes, lockdown, qemu
{code}
runpy.run_path("/mnt/runner/run.py", run_name="__main__")
""".encode(), "run.py")
    return f"/run/{name}/run.py"


def running(**options):
    runner = start(**options)
    check("the VM read its name from QubesDB",
          wait_for(lambda: qubesdb("read", "/seen") == NAME, 60))
    return runner


write_file(FILE)
write_file("/run/bad name")
write_file("/run/unknown", colour="red")
refused("a bad qube name", "/run/bad name", "bad qube name")
refused("an unknown key", "/run/unknown", "colour")
real = shutil.which("qubesdb-daemon")
with open(real, "rb") as program:  # goes to the background, as if built without systemd
    forks = with_program("forks", program.read().replace(b"NOTIFY_SOCKET", b"NOTIFY_NOBODY"))
refused("a daemon that goes to the background", FILE, "without systemd", env=forks)
check("  and no lock was made", not os.path.exists("/run/anyqube"))

FOLDER = pathlib.Path("/var/run/qubes")


def folder():
    return [(path.name, *path.lstat()[:6]) for path in (FOLDER, *sorted(FOLDER.iterdir()))]


(FOLDER / "qubesdb.sock").touch()  # as on a Qubes computer
before = folder()
refused("a directory that something else uses", FILE, "in use by something else")
check("  and it did not change", folder() == before)
(FOLDER / "qubesdb.sock").unlink()

# A daemon that needs 5 seconds to start: the VM must not run before it is ready.
slow = start(env=with_program(
    "slow", f'#!/bin/sh\n# passes NOTIFY_SOCKET on\nsleep 5\nexec {real} "$@"\n'.encode()))
check("a VM waits for a slow daemon", wait_for(lambda: "vm" in processes(), 5))
time.sleep(4)
check("  and has not run yet", os.path.getsize(CONSOLE) == 0)
check("  and runs afterwards", wait_for(lambda: qubesdb("read", "/seen") == NAME, 60))

refused("a second start of a running qube", FILE, "already running")
cid = int(processes()["daemon"][1][-2])
with mock.patch("random.randint", side_effect=[cid, cid, cid - 1 if cid > 3 else 4]) as pick:
    check("a CID in use is not taken again", run.claim_cid()[1] != cid and pick.call_count == 3)
check("the runner reports success", end("the VM shuts down", slow) == 0)
check("the runner reports an error", end("the kernel panics", running(), stop="panic") == 1)

end("QEMU is killed", running(), "vm")
for kind in "runner", "daemon":
    end(f"the {kind} is killed", running(), kind)
    left = {path.name: path.lstat().st_uid for path in FOLDER.glob(f"qubesdb.{NAME}.*")}
    check(f"  and its files are left, not owned by root: {left}",
          len(left) == 3 and min(left.values()) > lockdown.FIRST_DAEMON)
end("the runner is asked to stop", running(), "runner", signal.SIGTERM)

for step in range(12):
    runner = start(stdout=subprocess.PIPE)
    time.sleep(step / 50)
    runner.kill()
    when = "after" if runner.communicate()[0] else "during"
    check(f"killed {when} its start: nothing is left", wait_for(lambda: not processes(), 10))
end("after all that", running(), "runner", signal.SIGTERM)
check("the CID is not in the file", "cid" not in open(FILE, encoding="utf-8").read())

# The lock-down of QEMU, tried on the running process.
SOCKET = "print ((int (*)(int, int, int)) socket)(40, 1, 0)"  # AF_VSOCK, SOCK_STREAM
ERRNO = "print *((int *(*)(void)) __errno_location)()"
FORK = "print ((int (*)(void)) fork)()"
PROBE = """
import os, sys
for path in sys.argv[1:]:
    try:
        os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        print(path, flush=True)
    except OSError:
        pass
"""


def gdb(*commands):
    """Has the running QEMU make these calls."""
    arguments = [word for command in commands for word in ("-ex", command)]
    done = subprocess.run(["gdb", "-nx", "-batch", "-p", str(processes()["vm"][0]), *arguments],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                          check=False)
    return done.stdout + done.stderr


def opened(lock_down):
    """The files of the running QEMU that a process started like another QEMU can open."""
    vm = processes()["vm"][0]
    paths = [f"/proc/{vm}/mem", f"/run/anyqube/{NAME}.lock",
             *(f"/proc/{vm}/fd/{number}" for number in os.listdir(f"/proc/{vm}/fd"))]
    with open(os.devnull, "rb") as null:
        probe = run.spawner(null, [])([sys.executable, "-c", PROBE, *paths], lock_down=lock_down,
                                      stdout=subprocess.PIPE, text=True)
        return probe.communicate(timeout=20)[0].split()


runner = running()
vm, arguments = processes()["vm"]
cid = int(processes()["daemon"][1][-2])
user = str(lockdown.FIRST_USER + cid)
kvm = str(lockdown.identity(cid)["extra_groups"][0])
wanted = {"Uid": [user] * 4, "Gid": [user] * 4, "Groups": [kvm], "CapPrm": ["0" * 16],
          "CapEff": ["0" * 16], "NoNewPrivs": ["1"], "Seccomp": ["2"], "Seccomp_filters": ["2"]}
threads = list(pathlib.Path(f"/proc/{vm}/task").glob("*/status"))
for thread in threads:
    status = dict(line.split(":", 1) for line in thread.read_text().splitlines())
    found = {key: status[key].split() for key in wanted}
    check(f"QEMU thread {status['Name'].strip()} is locked down: {found}", found == wanted)
check(f"  and these were all {len(threads)} threads", len(threads) > 1)
other = cid + 1 if cid < 65535 else 3
check("another qube's user can open none of its files", opened(other) == [])
output = gdb(SOCKET, ERRNO)
check(f"QEMU cannot make a vsock socket: {output[-60:]!r}", "$1 = -1\n$2 = 1\n" in output)
output = gdb(FORK, ERRNO)  # QEMU 8.2 is killed for it, 9.1 gets an error
# gdb often loses a killed process before it can name the signal, so look for the process.
killed = "$1 =" not in output and wait_for(lambda: "vm" not in processes(), 5)
check(f"QEMU cannot start a process, {killed=}: {output[-300:]!r}",
      killed or "$1 = -1\n$2 = 1\n" in output)
if not killed:
    runner.terminate()
check("  and nothing is left", wait_for(lambda: not processes(), 10) and runner.wait(5) == 1)

# The lock-down of the QubesDB daemon.
ATTACK = """
import os, socket, sys
os.chdir("/")
base = "/var/run/qubes/"
victim = base + "qubesdb." + sys.argv[1]
mine = base + "mine"
def reach(path):
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(path)
def replace(path):
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(mine)
    try:
        os.rename(mine, path)
    except OSError:
        os.unlink(mine)
        raise
for what, action, path in (
        ("enter", os.stat, victim + ".sock"),
        ("read", reach, victim + ".ro.sock"), ("write", reach, victim + ".sock"),
        ("replace", replace, victim + ".sock"), ("delete", os.unlink, victim + ".sock"),
        ("delete-ro", os.unlink, victim + ".ro.sock"),
        ("policy", replace, base + "policy.sock"),
        ("delete-policy", os.unlink, base + "policy.sock")):
    try:
        action(path)
        print(what, flush=True)
    except OSError:
        pass
"""


def attack(**who):
    """What a process with these rights can do to the QubesDB daemon that runs."""
    with open(os.devnull, "rb") as null:
        probe = run.spawner(null, [])([sys.executable, "-c", ATTACK, NAME],
                                      stdout=subprocess.PIPE, text=True, **who)
        return probe.communicate(timeout=20)[0].split()


runner = running()
flags = [line.split()[1:] for line in pathlib.Path(
    f"/proc/{processes()['vm'][0]}/smaps").read_text().splitlines() if line.startswith("VmFlags:")]
check(f"the kernel may merge no memory of QEMU with that of another VM: {len(flags)}",
      len(flags) > 10 and not any("mg" in line for line in flags))
daemon, arguments = processes()["daemon"]
cid = int(arguments[-2])
user = str(lockdown.FIRST_DAEMON + cid)
wanted = {"Uid": [user] * 4, "Gid": [user] * 4, "Groups": [str(lockdown.FIRST_DAEMON)],
          "CapPrm": ["0" * 16], "CapEff": ["0" * 16], "NoNewPrivs": ["1"]}
for thread in pathlib.Path(f"/proc/{daemon}/task").glob("*/status"):
    status = dict(line.split(":", 1) for line in thread.read_text().splitlines())
    found = {key: status[key].split() for key in wanted}
    check(f"a thread of the QubesDB daemon has no root rights: {found}", found == wanted)
qemu_user = os.stat(f"/proc/{processes()['vm'][0]}").st_uid
check(f"  and QEMU has another user: {qemu_user}", qemu_user == lockdown.FIRST_USER + cid)
other = cid + 1 if cid < 65535 else 3
ordinary = {"user": lockdown.FIRST_USER, "group": lockdown.FIRST_USER, "extra_groups": []}
files = folder()
found = attack(daemon_of=other)
check(f"another daemon can only read: {found}", found == ["enter", "read"])
check("its own QEMU can reach nothing", attack(lock_down=cid) == [])
check("a qrexec-daemon can reach nothing", attack(qrexec_of=cid) == [])
check("an ordinary user can reach nothing", attack(**ordinary) == [])
check("  and all files are still there", [f[:3] for f in folder()] == [f[:3] for f in files])
with socket.socket(socket.AF_UNIX) as client:
    check("not even root can connect to policy.sock",
          client.connect_ex(str(FOLDER / "policy.sock")) == errno.ECONNREFUSED)
# The same attacks must work without the protection, or they prove nothing.
FOLDER.chmod(0o1777)
found = attack(**ordinary), attack(lock_down=cid)
check(f"without the mode of the directory both get in: {found}",
      found == (["enter", "read"], ["enter"]))
FOLDER.chmod(0o1770)
(FOLDER / f"qubesdb.{NAME}.sock").chmod(0o666)
found = attack(daemon_of=other)
check(f"with QubesDB's default another daemon can write: {found}",
      found == ["enter", "read", "write"])
(FOLDER / "policy.sock").unlink()
found = attack(daemon_of=other)
check(f"without the placeholder it can take policy.sock: {found}", "policy" in found)
(FOLDER / "policy.sock").unlink(missing_ok=True)
(FOLDER / "policy.sock").touch()
FOLDER.chmod(0o770)
found = attack(daemon_of=other)
check(f"without the sticky bit it can do everything: {found}", len(found) == 8)
FOLDER.chmod(0o1770)
end("after the attacks", runner, "runner", signal.SIGTERM)
(FOLDER / "policy.sock").touch()
os.chown(FOLDER / "policy.sock", lockdown.FIRST_DAEMON + other, -1)
refused("a policy.sock that is not root's", FILE, "not our placeholder")
(FOLDER / "policy.sock").unlink()

runner = running(program=changed("unlocked", """
lockdown.identity = lambda cid: {}
lockdown.apply = lambda: None
qemu.SANDBOX = []"""))
files = opened(None)
check(f"without the lock-down the files open: {files}",
      any(f.endswith("/mem") for f in files) and any(f.endswith(".lock") for f in files)
      and any("/fd/" in f for f in files))
output = gdb(SOCKET, FORK)
results = [int(line.split(" = ")[1]) for line in output.splitlines() if line.startswith("$")]
check(f"  and both calls succeed: {results} {output[-300:]!r}",
      len(results) == 2 and min(results) > 0)
os.kill(results[1], signal.SIGKILL)  # the new process
end("without the lock-down", runner, "runner", signal.SIGTERM)

ran = os.path.getsize(CONSOLE)
for what, code, reason in (
        ("the user", "lockdown.FIRST_USER = 0x60000000", "Invalid argument"),
        ("the group", "lockdown.grp.getgrnam = {}.__getitem__", "no group kvm"),
        ("no_new_privs", "lockdown.PR_SET_NO_NEW_PRIVS = 9999", "preexec_fn"),
        ("the socket filter", "lockdown.socket_filter = lambda: b''", "preexec_fn"),
        ("QEMU's sandbox", "lockdown.REFUSED += 317,  # seccomp", "-sandbox"),
        ("the daemon's user", "lockdown.daemon_identity = lambda cid: {'user': 0x60000000}",
         "Invalid argument"),
        ("the daemon's group", "lockdown.daemon_identity = lambda cid: {'group': 0x60000000}",
         "Invalid argument"),
        ("the daemon's no_new_privs",
         "lockdown.apply_to_daemon = lambda: lockdown.prctl(9999, 1)", "preexec_fn")):
    refused(f"{what} cannot be set", FILE, reason,
            program=changed(what.replace(" ", "-"), code))
check("  and none of these VMs ran", os.path.getsize(CONSOLE) == ran)

for kind, first in (("lock_down", lockdown.FIRST_USER), ("daemon_of", lockdown.FIRST_DAEMON),
                    ("qrexec_of", lockdown.FIRST_QREXEC)):
    sleeper = run.spawner(open(os.devnull, "rb"), [])(["sleep", "60"], **{kind: cid})
    status = dict(line.split(":", 1) for line in pathlib.Path(
        f"/proc/{sleeper.pid}/status").read_text().splitlines())
    found = [status[key].split() for key in ("Uid", "Gid", "CapPrm", "CapEff", "NoNewPrivs")]
    check(f"a process has no root rights, {kind}: {found}",
          found == [[str(first + cid)] * 4] * 2 + [["0" * 16]] * 2 + [["1"]])
    with mock.patch("random.randint", side_effect=[cid, other]):
        check(f"a CID is not taken while a process has its user, {kind}",
              run.claim_cid()[1] == other)
    sleeper.kill()
    sleeper.wait()

refused("a QEMU that sends an endless line", FILE, "overlong", env=with_program("endless", b"""\
#!/usr/bin/env python3
import os, re, sys
control = int(re.search("fd=([0-9]+)", " ".join(sys.argv))[1])
os.write(control, b'{"return": {}}\\n' * 2)
while True:
    os.write(control, b"x" * 65536)
    os.write(1, b"chunk\\n")
""", "qemu-system-x86_64"))
with open(CONSOLE, encoding="utf-8", errors="replace") as console:
    check("  and the runner stopped reading", 0 < console.read().count("chunk") < 20)

# The directory of the sockets, here without the mount that run.sh puts there.
subprocess.run(["umount", FOLDER], check=True)
with open("/run/anyqube/.sockets", "w", encoding="utf-8") as other_runner:
    fcntl.flock(other_runner, fcntl.LOCK_SH)
    end("another runner still runs", running(), "runner", signal.SIGTERM)
    check("  and the directory of the sockets stays", os.listdir(FOLDER) == ["policy.sock"])
end("the last runner ends", running(), "runner", signal.SIGTERM)
check("  and the directory of the sockets is gone", not FOLDER.exists())
