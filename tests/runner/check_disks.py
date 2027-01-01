# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts qubes with disks. Called by run.sh: "disks", "full" and "guid" use the tiny VM, and
"anyqube", "fedora", "hangs", "messages", "network", "qrexec", "terminal", "windows", "xorg" and "xterm" the
template. All private disks are fake and made here."""
import array
import contextlib
import errno
import fcntl
import hashlib
import json
import mmap
import os
import pathlib
import re
import shutil
import select
import signal
import struct
import subprocess
import sys
import termios
import time

sys.path.insert(0, "runner")
import check_anyqube as with_anyqube  # noqa: E402
import check_startup as with_startup  # noqa: E402
import check_guid as with_guid  # noqa: E402
import check_messages as with_messages  # noqa: E402
import check_network as with_network  # noqa: E402
import check_xterm as with_xterm  # noqa: E402
import lockdown  # noqa: E402
import reports  # noqa: E402
import window_memory  # noqa: E402

RUN = pathlib.Path("/run")
DISKS = RUN / "disks"
BUILD = "/mnt/build"
LOGS = pathlib.Path(BUILD, "runner-logs")  # of a test that failed, whole
FIX = {"kernel": f"{BUILD}/vmlinuz", "initrd": f"{BUILD}/runner-initramfs.cpio", "memory": 256}


# What QubesDB and qrexec write when a qube stops, also normally.
STOPS = "vchan closed|reconnecting|terminating|qrexec-agent has disconnected"


def check(what, ok):
    print("ok:" if ok else "FAIL:", what, flush=True)
    if not ok:
        for log in sorted([*RUN.glob("*.err"), *RUN.glob("*.log")]):
            print(f"== {log}\n" + log.read_text(errors="replace")[-6000:])
            shutil.copy(log, LOGS / f"{sys.argv[1]}-{log.name}")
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


def lock_free(name):
    """Whether the VM, the daemons and the runner of this qube have all ended. Each holds it."""
    try:
        with open(f"/run/anyqube/{name}.lock", "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except FileNotFoundError:  # it was refused before
        pass
    return True


class Qube:
    def __init__(self, name, console=True, path="", program="runner/run.py", terminal=None,
                 **settings):
        """path is a directory whose programs replace those of the same name. terminal is where the
        messages go; without it said() has them."""
        self.log = RUN / f"{name}.log"
        self.log.unlink(missing_ok=True)
        (RUN / name).write_text(json.dumps({"version": 1, **FIX, **{
            key: str(value) if isinstance(value, pathlib.Path) else value
            for key, value in settings.items()}}), encoding="utf-8")
        self.name, self.errors = name, RUN / f"{name}.err"
        with open(self.errors, "wb") as errors:
            self.runner = subprocess.Popen(
                [program, *(["--console", self.log] if console else []), RUN / name],
                stdout=terminal or subprocess.DEVNULL, stderr=terminal or errors,
                env={**os.environ, "PATH": f"{path}:{os.environ['PATH']}"} if path else None)

    def said(self):
        return self.errors.read_text(encoding="utf-8")

    def ends(self, what, code, text, seconds=100):
        """The runner ends with this code and says this. Its VM and daemons are gone too."""
        began = time.monotonic()
        found = wait_for(lambda: self.runner.poll() is not None, seconds)
        check(f"{self.name}: {what}: exit code {self.runner.returncode} after "
              f"{time.monotonic() - began:.1f} s, {self.said()[-300:]!r}",
              found and self.runner.returncode == code and text in self.said()
              and not processes(self.name))
        if code == 0:
            check("  and shows no line that looks like an error", not re.search(STOPS, self.said()))
        # A second start of a running qube is no case here, so the lock is that of this one.
        check("  and nothing holds its lock", wait_for(lambda: lock_free(self.name), 2))


def new_private(name, size="64M"):
    path = DISKS / f"{name}.img"
    subprocess.run(["template/new-private.sh", path, size], check=True)
    return path


def state(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def needs_recovery(path):
    with open(path, "rb") as file:
        return bool(file.read(2048)[1024 + 0x60] & 4)


def mounted(path):
    """Whether this disk was ever mounted: ext4 stores the time. new-private.sh leaves it 0."""
    with open(path, "rb") as file:
        return any(file.read(2048)[1024 + 0x2C:1024 + 0x30])


def tiny():
    template, private, other = DISKS / "template", new_private("a"), new_private("b")
    template.write_bytes(bytes(1 << 20))
    FIX["modules"] = str(shutil.copy(template, DISKS / "modules"))
    (DISKS / "symlink").symlink_to(private)
    (DISKS / "hardlink").hardlink_to(private)
    no_label = shutil.copy(private, DISKS / "no-label")
    subprocess.run(["e2label", no_label, "other"], check=True)
    (DISKS / "empty").write_bytes(bytes(1 << 20))

    def start(ready=True):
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
        if not ready:
            return qube
        database(qube, "write", "/ready", "say so")  # the rules below are those of a ready qube
        check("  and says that it is ready", wait_for(
            lambda: b"ANYQUBE-INIT READY" in qube.log.read_bytes(), 10))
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

    # Before it is ready, only the user kills it, and each message says what the next Ctrl-C does.
    one = start(ready=False)
    os.kill(processes("one")[-1], signal.SIGKILL)
    check("the runner says that a helper ended", wait_for(
        lambda: "its QubesDB ended, so the qube has to stop" in one.said(), 10))
    for _ in range(2):  # as from a closed terminal
        one.runner.send_signal(signal.SIGHUP)
        time.sleep(2)
    check(f"  and that the next Ctrl-C does not kill: {one.said()!r}", one.runner.poll() is None
          and one.said().count("The next Ctrl-C does not kill the qube yet") == 1)
    one.runner.send_signal(signal.SIGINT)
    check("  and after that one, that the next one does", wait_for(
        lambda: "The next Ctrl-C kills the qube at once" in one.said(), 10))
    time.sleep(2)
    check("  and it still runs", one.runner.poll() is None)
    one.runner.send_signal(signal.SIGINT)
    one.ends("a second Ctrl-C kills it", 1, "because of a second Ctrl-C. It had to stop because "
             "its QubesDB ended", 10)


def initrd(name, change=lambda etc: None):
    files, path = DISKS / f"{name}-files", DISKS / f"{name}.cpio"
    shutil.copytree("tests/runner/fedora-files", files)
    change(files / "etc")
    subprocess.run(["template/initramfs.sh", path, files], check=True)
    return path


def worked(qube):
    """Waits for the file in /home. Returns what it held before and what it holds now."""
    found = wait_for(lambda: qube.runner.poll() is not None or qube.log.exists() and
                     reports.work(qube.log), 150)
    check(f"{qube.name}: Fedora runs and wrote a file in /home", isinstance(found, re.Match)
          and found[1] != found[2])  # the same twice: it could not write the new one
    return found.groups()


def own_etc():
    """Makes a copy of /etc that only this test sees."""
    copy = RUN / "etc"
    if not copy.exists():
        # Some files cannot be read here. The test needs none of them.
        subprocess.run(["cp", "-rd", "/etc", copy], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["mount", "--bind", copy, "/etc"], check=True)


def set_zone(zone):
    """Changes the time zone of the host."""
    own_etc()
    pathlib.Path("/etc/localtime").unlink(missing_ok=True)
    pathlib.Path("/etc/localtime").symlink_to(f"/usr/share/zoneinfo/{zone}")


def check_settings(qube, zone):
    """Name in QubesDB, name of Fedora, zone, then the state of our check and two services."""
    check_line(qube, "Fedora has the settings of the host",
               f"ANYQUBE-SETTINGS {qube.name} {qube.name} {zone} active active inactive")


def check_line(qube, what, line):
    check(f"{qube.name}: {what}: {line}", reports.has_line(qube.log, line))


def check_network(disk):
    """The network services start when asked, and give a qube without a card no network."""
    report = subprocess.check_output(
        ["debugfs", "-R", "cat /home/user/anyqube-network", disk], text=True, errors="replace")
    print(report, flush=True)
    lines = report.splitlines()
    for what, line in [
            ("ip, ss and nft run", "programs: run"),
            ("no network service starts by itself", "at boot:" + 5 * " inactive"),
            ("the network services start", "started:" + 5 * " active"),
            ("  and the firewall service did not start again", "restarts: 0"),
            ("  and miss no file or program", "missing:"),
            ("  and open no port", "new ports:"),
            ("the only network card is the loopback", "cards: lo"),
            ("  with only its own addresses", "addresses: lo 127.0.0.1/8 lo ::1/128"),
            ("  and no route leads elsewhere", "routes:")]:
        check(what, line in lines)
    check("the firewall rules are loaded", re.search("^tables: .*table ip qubes( |$)", report,
                                                     re.MULTILINE))


def replaced(program, script):
    """A directory with a script in place of this program. REAL in it is the real one."""
    folder = RUN / f"{program}-{len(list(RUN.iterdir()))}"
    folder.mkdir()
    (folder / program).write_text(
        "#!/bin/bash\n" + script.replace("REAL", shutil.which(program)), encoding="utf-8")
    (folder / program).chmod(0o755)
    return folder


def no_settings():
    """Fedora must stop before it mounts the private disk."""
    def without(key):
        return replaced("qubesdb-cmd", f"""args=()
while [ $# -gt 0 ]; do
    if [ "$1" = {key} ]; then shift; else args+=("$1"); fi
    shift
done
exec REAL "${{args[@]}}"
""")

    def no_script(etc):
        folder = etc / "systemd/system/anyqube-settings.service.d"
        folder.mkdir()
        (folder / "test.conf").write_text(
            "[Service]\nExecStart=\nExecStart=/missing\n", encoding="utf-8")

    def other_template(etc):
        folder = etc.parent / "usr/lib/qubes/init"
        folder.mkdir(parents=True)
        (folder / "qubes-sysinit.sh").write_text("exit 0\n", encoding="utf-8")

    def other_wait(etc):
        folder = etc.parent / "usr/lib/qubes/init"
        folder.mkdir(parents=True)
        known = "while [ ! -e /dev/xen/xenbus ]; do\n  sleep 0.1\ndone\n"
        (folder / "qubes-sysinit.sh").write_text(
            known + "until [ -e /dev/xen/other ]; do sleep 1; done\n", encoding="utf-8")

    # This daemon waits for another qube, so nothing answers this one.
    nobody = replaced("qubesdb-daemon", """# passes NOTIFY_SOCKET on
exec REAL "$1" $(($2 > 3 ? $2 - 1 : 4)) "$3"
""")
    qubes = []
    for name, text, options in [  # all at the same time
            ("nodaemon", "nodaemon | no settings: QubesDB did not start", {"path": nobody}),
            ("nozone", "nozone | the setting /qubes-timezone is missing",
             {"path": without("/qubes-timezone")}),
            ("noseed", "noseed | the setting /qubes-random-seed is missing",
             {"path": without("/qubes-random-seed")}),
            ("nocheck", "the VM crashed or restarted", {"initrd": initrd("nocheck", no_script)}),
            ("noxen", "noxen | qubes-sysinit did not work",
             {"initrd": initrd("noxen", other_template)}),
            ("waits", "waits | qubes-sysinit did not work",
             {"initrd": initrd("waits", other_wait)})]:
        disk = new_private(name, "256M")
        qubes.append((Qube(name, private=disk, **options), text, disk))
    for qube, text, disk in qubes:
        qube.ends("Fedora stops", 1, text)
        check("  and never mounted the private disk", not mounted(disk))

    set_zone("Mars/Base")
    disk = new_private("mars", "256M")
    before = state(disk)
    qube = Qube("mars", private=disk)
    qube.ends("an unknown time zone of the host", 1, "unknown time zone", 10)
    check("  and QEMU did not start", state(disk) == before and not qube.log.read_bytes()
          and not pathlib.Path("/run/anyqube/mars.lock").exists())  # made before QEMU starts


def pretend_windows():
    """A program in place of qubes-guid, and a screen that does not exist. The window program of
    Fedora waits for the real one, which check_guid.py and check_xterm.py test. It says that it has
    connected in the same way."""
    folder = RUN / "pretended"
    folder.mkdir()
    (folder / "qubes-guid").write_text("""#!/bin/bash
exec {ANYQUBE_WINDOWS}>&-  # the real one also closes it when the X server has it
touch /run/qubes/appviewer.lock
exec sleep infinity
""", encoding="utf-8")
    (folder / "qubes-guid").chmod(0o755)
    (folder / "cookies").write_bytes(with_guid.entry(with_guid.guid.LOCAL, b"7", b"invented"))
    os.environ.update(PATH=f"{folder}:{os.environ['PATH']}", DISPLAY=":7",
                      XAUTHORITY=str(folder / "cookies"))


def use_template():
    FIX.update(kernel=f"{BUILD}/template/vmlinuz", template=f"{BUILD}/template/root.img",
               initrd=str(initrd("good")), memory=2048,
               modules=f"{BUILD}/template/modules.img")


def command(name, text, *options, data=b""):
    """Runs this in the qube. Returns the exit code, the output and the error output."""
    done = subprocess.run(["runner/command.py", *options, name, text], input=data,
                          capture_output=True, timeout=120, check=False)
    return done.returncode, done.stdout, done.stderr


def running(name, text):
    """Starts this in the qube and waits until it runs there."""
    client = subprocess.Popen(["runner/command.py", name, f"echo started; {text}"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL)
    check(f"{name}: runs {text!r}", client.stdout.readline() == b"started\n")
    return client


def alive(*words):
    """The process IDs of everything that belongs to a qube, also qrexec and the runner.
    Not those in state Z: they have ended, and nobody here collects them."""
    lines = subprocess.check_output(["ps", "-eww", "-o", "pid=,stat=,args="], text=True)
    return [int(line.split()[0]) for line in lines.splitlines() if re.search(
        r"^ *\d+ [^Z].*(qemu-system-x86_64 |qubesdb-daemon |qrexec-|run\.py |command\.py )", line)
        and set(words) <= set(re.split(r"[ /]", line))]


def family(*parents):
    """The exact process IDs of these processes and of everything that they started."""
    lines = subprocess.check_output(["ps", "-eo", "pid=,ppid="], text=True).splitlines()
    pairs, found = [tuple(map(int, line.split())) for line in lines], set(parents)
    while more := {pid for pid, parent in pairs if parent in found} - found:
        found |= more
    return found


def cut_off(what, clients):
    codes = [client.wait(30) for client in clients]
    check(f"{what}: no command looks like success: {codes}", 0 not in codes)


CONNECT = """import socket, sys
with socket.socket(socket.AF_UNIX) as s:
    print(s.connect_ex(sys.argv[1]))"""


def check_socket(name, other):
    """Who can open the socket for the commands of this qube?"""
    folder = pathlib.Path(lockdown.QREXEC, name)
    own = folder.stat().st_uid - lockdown.FIRST_QREXEC
    cid = pathlib.Path(lockdown.QREXEC, other).stat().st_uid - lockdown.FIRST_QREXEC

    def connects(identity):
        return int(subprocess.check_output(
            [sys.executable, "-c", CONNECT, folder / f"qrexec.{name}"], **identity)) == 0
    others = [lockdown.daemon_identity(cid), lockdown.qrexec_identity(cid), lockdown.identity(cid),
              lockdown.daemon_identity(own), lockdown.identity(own)]
    check("no other daemon and no QEMU can open the socket for commands",
          not any(map(connects, others)) and connects(lockdown.qrexec_identity(own)))
    folder.chmod(0o711)  # without the protection the same attempt works
    check("  and only the mode of the directory stops them", all(map(connects, others)))
    folder.chmod(0o700)


def check_rights(name):
    """qrexec-daemon and qrexec-client have no rights of root while a command runs."""
    client = running(name, "exec sleep 1000")
    user = str(pathlib.Path(lockdown.QREXEC, name).stat().st_uid)
    wanted = {"Uid": [user] * 4, "Gid": [user] * 4, "Groups": [], "CapPrm": ["0" * 16],
              "CapEff": ["0" * 16], "NoNewPrivs": ["1"]}
    daemon = alive("qrexec-daemon", name)
    for process in *daemon, client.pid:
        lines = pathlib.Path(f"/proc/{process}/status").read_text().splitlines()
        status = dict(line.split(":", 1) for line in lines)
        found = {key: status[key].split() for key in wanted}
        check(f"{status['Name'].strip()} has no root rights: {found}", found == wanted)
    check("  and these were both", len(daemon) == 1)
    client.kill()
    client.wait()


def calls(ran):
    """Two functions with which Fedora calls the host."""
    def call(name, target, service="test.Host"):
        ran.unlink(missing_ok=True)
        code, output, _ = command(name, f"echo hi | qrexec-client-vm {target} {service}")
        return code, output, ran.exists()

    def refused(qube, target, reason):
        found = call(qube.name, target)
        time.sleep(1)  # the line goes through the runner, and a second one would too
        lines = [line for line in qube.said().splitlines() if line.startswith(
            f"qrexec-policy: refused test.Host from {qube.name} to {target}: {reason}")]
        check(f"{qube.name}: a call to {target} is refused and logged: {found} {lines}",
              found == (126, b"", False) and len(lines) == 1)
    return call, refused


def qrexec():
    use_template()
    services, rules, ran = RUN / "services", RUN / "rules", RUN / "ran/file"
    services.mkdir()
    ran.parent.mkdir()
    ran.parent.chmod(0o777)
    (services / "test.Host").write_text(f"""#!/bin/sh
read -r line
echo "$QREXEC_REMOTE_DOMAIN sent $line to $(id -u)"
touch {ran}
exit 5
""", encoding="utf-8")
    (services / "test.Host").chmod(0o755)
    path = replaced("qrexec-daemon", f"""export QREXEC_SERVICE_PATH={services}
export ANYQUBE_QREXEC_RULES={rules}
exec REAL "$@"
""")

    def no_agent(etc):
        folder = etc / "systemd/system/qubes-qrexec-agent.service.d"
        folder.mkdir()
        (folder / "50_test.conf").write_text(
            "[Unit]\nConditionPathExists=/missing\n", encoding="utf-8")

    first, second = new_private("a", "256M"), new_private("b", "256M")
    a, b = Qube("a", path=path, private=first), Qube("b", private=second)
    c = Qube("c", private=new_private("c", "256M"), initrd=initrd("no-agent", no_agent))
    # The answer takes 60 seconds. The checks up to its end run at the same time. It starts before
    # Fedora is up, because the runner stops c 60 seconds after that.
    check("c starts", wait_for(pathlib.Path(lockdown.QREXEC, "c").exists, 20))
    called = time.monotonic()
    silent = subprocess.Popen(["runner/command.py", "c", "true"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    began = time.monotonic()
    ready = wait_for(lambda: a.runner.poll() is not None or
                     command("a", "echo ready")[:2] == (0, b"ready\n"), 150)
    check(f"Fedora runs commands after {time.monotonic() - began:.0f} s",
          ready and a.runner.poll() is None)
    worked(c)
    found = command("a", "echo hello; exit 7")
    check(f"output and exit code arrive: {found}", found == (7, b"hello\n", b""))
    found = command("a", "echo out; echo err >&2; exit 3")
    check(f"error output arrives by itself: {found}", found == (3, b"out\n", b"err\n"))
    found = command("a", "id -un"), command("a", "id -un", "--root")
    check(f"a command runs as user, and as root when asked for: {found}",
          found == ((0, b"user\n", b""), (0, b"root\n", b"")))
    data = os.urandom(3_000_000)
    code, output, _ = command("a", "cat", data=data)
    check(f"3 MB arrive unchanged in both directions: {len(output)}", code == 0 and output == data)
    found = command("nobody", "true")
    check(f"a qube that does not run: {found}", found[0] == 125 and b"not running" in found[2])
    ours, theirs = os.openpty()
    subprocess.run(["runner/command.py", "a", r"printf 'x\033[1m'"], stdout=theirs,
                   stdin=subprocess.DEVNULL, check=True)
    check("a terminal gets no control characters", os.read(ours, 100) == b"x_[1m")

    call, refused = calls(ran)
    check("b runs commands too", command("b", "true")[0] == 0)
    refused(b, "dom0", "no usable rules: ANYQUBE_QREXEC_RULES is not set")
    refused(a, "dom0", "no usable rules")
    rules.write_text("a test.Host\n", encoding="utf-8")
    user = pathlib.Path(lockdown.QREXEC, "a").stat().st_uid
    found = call("a", "dom0")
    check(f"with a rule the same call works, without root: {found}",
          found == (5, f"a sent hi to {user}\n".encode(), True))
    refused(a, "b", "the target is not the host")
    check_socket("a", "b")
    check_rights("a")

    # Each shell could see its own program end first, and go on to a real exit code 0.
    ends = ["exec sleep 1000", "sleep 1000; exit 0", "sleep 1000 | cat; echo done"]
    clients = [running("a", text) for text in ends * 5]
    a.runner.send_signal(signal.SIGTERM)
    cut_off("Fedora stops", clients)
    a.ends("SIGTERM", 0, "stopping")

    clients = [running("b", text) for text in ends]
    # Only these exact processes may still be there, and only while that call or c waits.
    waiting = family(silent.pid, c.runner.pid)
    b.runner.kill()
    cut_off("the runner is killed", clients)
    check(f"  and nothing is left but the call that waits: {alive()} {sorted(waiting)}", wait_for(
        lambda: not set(alive()) - (
            waiting if None in (silent.poll(), c.runner.poll()) else set()), 10))

    a, b = Qube("a", private=first), Qube("b", private=second)
    check("both start again, one after its runner was killed",
          wait_for(lambda: command("a", "true")[0] == command("b", "true")[0] == 0, 150))
    clients = [running("b", text) for text in ends]
    cid = pathlib.Path(lockdown.QREXEC, "b").stat().st_uid - lockdown.FIRST_QREXEC
    os.kill(next(vm for vm in processes("-nodefaults") if os.stat(f"/proc/{vm}").st_uid ==
                 lockdown.FIRST_USER + cid), signal.SIGKILL)
    cut_off("the VM is killed", clients)
    b.ends("the VM is killed", 1, "")
    # The others come only if the daemons notice it before the runner stops them.
    check("  and what was held back is shown", "\nterminating\n" in b.said())
    clients = [running("a", text) for text in ends]
    os.kill(alive("qrexec-daemon", "a")[0], signal.SIGKILL)
    a.ends("its qrexec-daemon died", 1, "stopped cleanly because its qrexec-daemon ended")
    check("  and what QubesDB wrote is shown", "vchan closed\n" in a.said())
    check("  and the disk was stopped cleanly", not needs_recovery(first))
    cut_off("qrexec-daemon died", clients)

    output, error = silent.communicate(timeout=120)
    check(f"Fedora runs but never answers, for {time.monotonic() - called:.0f} s: "
          f"{silent.returncode} {output} {error}",
          silent.returncode == 125 and b"does not answer" in error)
    c.ends("no answer", 1, "c does not take commands: its program for them did not start within "
           "60 seconds. The qube is being stopped. Start it again.\n")
    check("  and the processes that were left out are gone too", wait_for(
        lambda: not waiting & set(alive()), 10))
    check(f"nothing of any qube is left: {alive()} {os.listdir(lockdown.QREXEC)}",
          not alive() and not os.listdir(lockdown.QREXEC))


def fedora():
    set_zone("Asia/Kathmandu")
    use_template()
    modules = pathlib.Path(FIX["modules"])
    before = state(modules)
    first, second = new_private("a", "256M"), new_private("b", "256M")
    subprocess.run(["debugfs", "-w", "-f", "-", second], check=True, capture_output=True,
                   input=b"write AGENTS.md lost-file\nclri lost-file\n")

    def network(etc):
        shutil.copytree("tests/runner/network-files/etc", etc, dirs_exist_ok=True)

    a = Qube("a", private=first, initrd=initrd("network", network))
    b = Qube("b", private=second)
    (found, wrote), _ = worked(a), worked(b)
    check("both run at once from one template", found == "nothing" and len(processes()) == 4)
    for qube in a, b:
        check_line(qube, "modules load by name, from a read-only place, and no risky protocol",
                   "ANYQUBE-MODULES loaded read-only")
        check_settings(qube, "Asia/Kathmandu +0545")
    check("both use the same modules disk", all(
        str(modules) in map(os.readlink, pathlib.Path(f"/proc/{vm}/fd").iterdir())
        for vm in processes("-nodefaults")))
    check("both disks are in use", needs_recovery(first) and needs_recovery(second))
    check(f"the owner sees the repair: {b.said()!r}", re.search(
        r"b \| fsck.ext4: .*lost-file", b.said()) and "has been repaired" in b.said())
    a.runner.send_signal(signal.SIGTERM)
    b.runner.send_signal(signal.SIGINT)
    a.ends("SIGTERM", 0, "stopping")
    b.ends("Ctrl-C", 0, "stopping")
    check_network(first)
    check("both disks were stopped cleanly", not (
        needs_recovery(first) or needs_recovery(second) or "not stopped" in a.said() + b.said()))

    set_zone("America/Phoenix")
    a, b = Qube("a", private=first), Qube("b", private=second)
    check("the file in /home survived", worked(a)[0] == wrote)
    worked(b)
    check_settings(a, "America/Phoenix -0700")  # so neither zone is just Fedora's default
    check("  and a private disk in use counts as mounted", mounted(first))
    b.runner.kill()
    check("the runner is killed: nothing is left", wait_for(lambda: len(processes()) == 2, 10))
    began = time.monotonic()
    os.kill(processes("a")[-1], signal.SIGKILL)
    a.ends("its QubesDB daemon died", 1, "stopped cleanly because its QubesDB ended")
    check("  and what qrexec wrote is shown", "qrexec-agent has disconnected\n" in a.said())
    check("  and the disk was stopped cleanly", not needs_recovery(first))
    check("  in under 30 seconds", time.monotonic() - began < 30)

    def no_rw(etc):
        (etc / "fstab").write_text("/dev/mapper/dmroot / ext4 defaults 1 1\n", encoding="utf-8")

    def no_script(etc):
        (etc / "anyqube-private.sh").write_text("exit 1\n", encoding="utf-8")

    b = Qube("b", private=second)
    check("an unclean stop is reported at the next start", wait_for(
        lambda: "not stopped cleanly the last time" in b.said(), 10))
    b.runner.kill()
    wait_for(lambda: not processes(), 10)
    says = " | /rw is not on the private disk"
    third = new_private("c", "256M")
    for qube, what, text in [  # all three run at the same time
            (Qube("log", private=first, initrd=initrd("no-rw", no_rw)), "/rw is temporary", says),
            (Qube("nolog", console=False, private=second, initrd=DISKS / "no-rw.cpio"),
             "/rw is temporary, no console file", says),
            (Qube("script", private=third, initrd=initrd("no-script", no_script)),
             "anyqube-private.sh cannot run", "")]:
        qube.ends(what, 1, text)
    no_settings()
    check("the modules disk is unchanged", state(modules) == before)


SMALL = 128 << 20


def fill(folder):
    """Fills the small file system of this test, never another one. Returns the file."""
    found = os.statvfs(folder)
    if not os.path.ismount(folder) or found.f_blocks * found.f_frsize != SMALL:
        raise RuntimeError(f"{folder} is not the small file system, so nothing was written")
    path = folder / "filler"
    with open(path, "xb", buffering=0) as file:
        for size in 1 << 20, 4096:
            try:
                for _ in range(SMALL // size):  # a second limit
                    file.write(bytes(size))
            except OSError as error:
                if error.errno != errno.ENOSPC:
                    raise
    check("the small file system is full", os.statvfs(folder).f_bavail == 0)
    return path


def database(qube, command, *arguments):
    """The answer of the QubesDB of this qube, or None."""
    done = subprocess.run(["qubesdb-cmd", "-c", command, "-d", qube.name, *arguments],
                          capture_output=True, text=True, timeout=10, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def written_by_guest(name):
    """The 20 MiB that tests/runner/guest.c writes into the file with this name."""
    words = array.array("Q", ((number + ord(name[0])) * 0x9e3779b97f4a7c15 & (1 << 64) - 1
                              for number in range((20 << 20) // 8)))
    return words.tobytes()


def full():
    small, other = DISKS / "small", DISKS / "other"
    small.mkdir()
    other.mkdir()
    for what in "no file system of its own", "another size":
        try:
            fill(other)
            check(f"the test does not fill a directory with {what}", False)
        except RuntimeError as error:
            check(f"the test does not fill a directory with {what}: {error}",
                  not list(other.iterdir()))
        if what != "another size":
            subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={2 * SMALL}", "tmpfs", other],
                           check=True)
    subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={SMALL}", "tmpfs", small], check=True)

    template = DISKS / "template"
    template.write_bytes(bytes(1 << 20))
    FIX["modules"] = str(shutil.copy(template, DISKS / "modules"))
    private = new_private("small/a", "256M")
    a = Qube("a", private=private, template=template)
    check("the tiny VM runs", wait_for(lambda: a.runner.poll() is not None or
                                       database(a, "read", "/seen") == "a", 30)
          and a.runner.poll() is None)
    database(a, "write", "/disk", "use it")
    found = wait_for(lambda: database(a, "read", "/mounted"), 10)
    check(f"  and has mounted the private disk: {found}", found == "yes")

    def ticks(seconds):
        before = int(database(a, "read", "/clock") or 0)
        time.sleep(seconds)
        return int(database(a, "read", "/clock") or 0) - before

    def pause(count, name):
        # First the command: once paused, the VM reads none. It waits 3 seconds before it writes.
        database(a, "write", "/write", name)
        check(f"the VM will write {name}", wait_for(
            lambda: database(a, "read", "/written") == f"{name} starts", 10))
        filler = fill(small)
        check("the runner says that the qube is paused", wait_for(
            lambda: a.said().count("The qube is paused until there is space") == count, 60))
        return filler

    found = ticks(3)
    check(f"a clock in the VM runs: {found}", found > 15)
    filler = pause(1, "first")
    found = ticks(10)  # the runner tries again in this time, so a few are right
    check(f"  and the clock stands still: {found}", found < 10)
    check("  and it names the private disk", f"the disk with {private} is full" in a.said())
    found = database(a, "read", "/written")
    check(f"  and it says so only once, and the write waits: {found}", found == "first starts"
          and a.said().count("is paused") == 1 and "continues" not in a.said())
    filler.unlink()
    check("with space the runner says that the qube continues",
          wait_for(lambda: a.said().count("The qube continues") == 1, 30))
    found = wait_for(lambda: (text := database(a, "read", "/written")) != "first starts" and text,
                     60)
    check(f"  and the write ends without an error: {found}", found == "first: no error")
    found = ticks(3)
    check(f"  and the clock runs again: {found}", found > 15)

    filler = pause(2, "second")
    a.runner.send_signal(signal.SIGTERM)
    check("a stop with a full disk needs space, and the runner says so",
          wait_for(lambda: "cannot stop cleanly before there is space" in a.said(), 10))
    time.sleep(5)
    check("  and the qube still waits", a.runner.poll() is None)
    filler.unlink()
    a.ends("space during the stop", 0, "stopping")
    check("  and the runner said that it continued", a.said().count("The qube continues") == 2)
    check("  and the disk was stopped cleanly", not needs_recovery(private))
    subprocess.run(["e2fsck", "-f", "-n", private], check=True)
    for name in "first", "second":
        found = subprocess.check_output(["debugfs", "-R", f"cat /{name}", private])
        check(f"  and {name} holds the right data: {len(found)}", found == written_by_guest(name))
    for folder in small, other:
        subprocess.run(["umount", folder], check=True)


class Screen:
    """A terminal of the host. As with sudo, it belongs to a person, not to root."""
    PERSON = lockdown.FIRST_USER + 196607  # the last user that run.sh maps

    def __init__(self):
        self.ours, self.theirs = os.openpty()
        os.fchown(self.theirs, self.PERSON, -1)
        os.fchmod(self.theirs, 0o620)
        self.resize(24, 80)
        self.before, self.seen, self.all = termios.tcgetattr(self.theirs), b"", b""

    def resize(self, rows, columns):
        fcntl.ioctl(self.theirs, termios.TIOCSWINSZ, struct.pack("4H", rows, columns, 0, 0))

    def start(self, arguments, **options):
        return subprocess.Popen(
            arguments, stdin=self.theirs, stdout=self.theirs, stderr=self.theirs,
            start_new_session=True, **options,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))

    def type(self, data):
        os.write(self.ours, data)

    def read(self):
        while select.select([self.ours], [], [], 0)[0]:
            data = os.read(self.ours, 65536)
            self.seen, self.all = self.seen + data, self.all + data
        return self.seen

    def shows(self, what, text, seconds=20):
        """Waits until the terminal received this. Forgets everything up to it."""
        ok = wait_for(lambda: text in self.read(), seconds)
        check(f"{what}: {text!r}" + ("" if ok else f" is not in {self.seen!r}"), ok)
        self.seen = self.seen.partition(text)[2]

    def restored(self):
        check("  and the terminal has its old screen and settings", b"\x1b[?1049l" in self.all
              and termios.tcgetattr(self.theirs) == self.before)

    def last_line(self):
        """Lets another tmux draw everything that arrived here, and returns its last line."""
        (RUN / "arrived").write_bytes(self.all)
        tmux = ["tmux", "-f", "/dev/null", "-S", RUN / "judge"]
        subprocess.run([*tmux, "new-session", "-d", "-x", "80", "-y", "24", ";", "set", "status",
                        "off", ";", "respawn-pane", "-k", f"stty raw -echo; cat {RUN}/arrived; "
                        f"touch {RUN}/drawn; sleep 100"], check=True)
        wait_for((RUN / "drawn").exists, 10)
        time.sleep(0.5)
        lines = subprocess.check_output([*tmux, "capture-pane", "-p"], text=True).split("\n")
        subprocess.run([*tmux, "kill-server"], check=True)
        return lines[23]


BECOME = """import os, sys
sys.path.insert(0, "runner")
import lockdown
lockdown.become_qrexec(int(sys.argv[1]))
try:
    os.close(os.open(os.ttyname(0), os.O_RDWR))
    sys.exit("this user can open the terminal by name, so the test shows nothing")
except PermissionError:
    os.execvp(sys.argv[2], sys.argv[2:])"""


def tmux_alone():
    """tmux works as the user of a qrexec-daemon, in a terminal that this user cannot open."""
    check("tmux is installed", shutil.which("tmux"))
    user = lockdown.FIRST_QREXEC + 1  # no VM has the CID 1
    folder, screen = lockdown.prepare_qrexec("alone", 1), Screen()
    inside = 'echo "user $(id -u)"; read -r x; echo "got $x"; read -r x; stty size; read -r x'
    client = screen.start(
        [sys.executable, "-c", BECOME, str(user), "tmux", "-f", "/dev/null",
         "-S", f"{folder}/terminal", "new-session", "sh", "-c", inside],
        env={"PATH": os.environ["PATH"], "TERM": "xterm-256color"})
    screen.shows("tmux draws, as the user of the daemon", f"user {user}".encode())
    screen.type(b"hello\r")
    screen.shows("  and takes input", b"got hello")
    screen.resize(30, 100)
    time.sleep(1)
    screen.type(b"\r")
    screen.shows("  and follows the size, less its own line", b"29 100")
    screen.type(b"\r")
    check("  and ends without an error", client.wait(10) == 0)
    screen.shows("  and says so", b"[exited]")
    screen.restored()
    check("  and nothing of that user is left", wait_for(lambda: not processes_of(user), 10))
    lockdown.remove_qrexec("alone")


def processes_of(user):
    """The process IDs of this user, without ended ones that nobody here collects."""
    lines = subprocess.check_output(["ps", "-eo", "pid=,uid=,stat="], text=True).splitlines()
    return [pid for pid, owner, stat in map(str.split, lines)
            if owner == str(user) and stat[0] != "Z"]


# Window title, clipboard, a link, a title hidden in the passthrough of tmux, clear the screen,
# then write to the last line.
HOSTILE = (r"printf '\033]0;x\007\033]2;x\033\\\033]52;c;eHh4\007\033]8;;http://x.invalid\033\\"
           r"link\033]8;;\033\\\033Ptmux;\033\033]2;x\007\033\\\033c\033[r\033[2J\033[3J"
           r"\033[999;1Hfake'")
REACHES = re.compile(rb"\x1b\](?:0|1|2|8|52);")


def open_terminal(name, *options):
    screen = Screen()
    client = screen.start(["runner/command.py", "--terminal", *options, name],
                          env={**os.environ, "TERM": "xterm-256color"})
    screen.shows("tmux asks what the terminal is", b"\x1b[>q")
    screen.type(b"\x1bP>|iTerm2 3.5\x1b\\")  # tmux passes links on to this one by default
    screen.shows(f"a prompt appears {options}", b"# " if options else b"$ ")
    return screen, client


def use_terminal():
    screen, client = open_terminal("a")
    screen.type(b"echo I am $(id -un).\r")
    screen.shows("commands work, as the normal user", b"I am user.")
    screen.type(b"echo size $(stty size).\r")
    screen.shows("the size is that of the host, less the last line", b"size 23 80.")
    screen.resize(30, 100)
    screen.type(b'until [ "$(stty size)" = "29 100" ]; do sleep 0.2; done; echo new $((1+1)).\r')
    screen.shows("  also after a change", b"new 2.")
    screen.type(b"echo cat $((4+4)).; cat -v\r")
    screen.shows("a program waits for keys", b"cat 8.")
    screen.type(b"\x02c\r")
    screen.shows("the keys of tmux go to the qube", b"^Bc")
    screen.type(b"\x03")
    user = pathlib.Path(lockdown.QREXEC, "a").stat().st_uid
    lines = subprocess.check_output(["ps", "-eo", "uid=,stat=,comm="], text=True).splitlines()
    found = [line for line in lines if re.search(r"^ *\d+ [^Z]\S* +tmux", line)]
    check(f"tmux runs as the user of the daemon: {found}",
          len(found) == 2 and {line.split()[0] for line in found} == {str(user)})
    sockets = list(pathlib.Path(lockdown.QREXEC, "a").glob("terminal-*/socket"))
    keys = subprocess.run(["tmux", "-S", *sockets, "list-keys"], capture_output=True, check=False)
    found = re.findall(rb"-T +(?:prefix|root) .*", keys.stdout)
    check(f"  and has no keys of its own: {found} {keys.stderr}", len(sockets) == 1 and not found
          and keys.returncode == 0)  # only those of its copy mode, which nothing can start
    screen.type(b"echo go $((1+2)).; sleep 1000\r")
    screen.shows("a program runs", b"go 3.")
    screen.type(b"\x03")
    screen.type(b"echo code $?.\r")
    screen.shows("  and Ctrl-C ends it, not the session", b"code 130.")
    screen.type(b"true\r\x04")
    check(f"Ctrl-D ends the session: {client.wait(20)}", client.returncode == 0)
    screen.shows("  and tmux says so", b"[exited]")
    screen.restored()

    screen, client = open_terminal("a", "--root")
    screen.type(b"echo I am $(id -un).\r")
    screen.shows("commands work, as root", b"I am root.")
    screen.type(b"exit 7\r")
    check(f"the exit code arrives: {client.wait(20)}", client.returncode == 7)

    raw = command("a", HOSTILE)[1]
    check("a hostile qube sends all this", len(REACHES.findall(raw)) == 6)
    screen, client = open_terminal("a")
    screen.type(HOSTILE.encode() + b"; echo; echo sent $((2+2)).\r")
    screen.shows("  and it is drawn", b"sent 4.")
    check(f"  but no command reaches the terminal: {REACHES.findall(screen.all)}",
          not REACHES.search(screen.all))
    line = screen.last_line()
    check(f"  and the last line still shows the name: {line!r}", line.strip() == "qube a")
    client.terminate()
    check(f"SIGTERM ends the session: {client.wait(20)}", client.returncode == 255)
    screen.shows("  and the program says so", b"the connection to a broke")
    screen.restored()


def refuses():
    screen, empty = Screen(), RUN / "empty"
    empty.mkdir()
    small = Screen()
    small.resize(1, 80)
    for what, reason, options in [
            ("one row", b"at least 2 rows", {"stdin": small.theirs}),
            *[(f"TERM is {term!r}", f"tmux cannot use this terminal, TERM={term!r}".encode(),
               {"env": {**os.environ, "TERM": term}}) for term in ("", "xterm-kitty", "dumb")],
            ("input is not a terminal", b"must be a terminal", {"stdin": subprocess.DEVNULL}),
            ("output is not a terminal", b"must be a terminal", {"stdout": subprocess.DEVNULL}),
            ("no tmux", b"tmux is not in PATH", {"env": {**os.environ, "PATH": str(empty)}})]:
        done = subprocess.run(
            [sys.executable, "runner/command.py", "--terminal", "a"], timeout=20, check=False,
            stderr=subprocess.PIPE, **{"stdin": screen.theirs, "stdout": screen.theirs, **options})
        check(f"refused, {what}: {done.stderr}", done.returncode == 125 and reason in done.stderr)


def terminal():
    # In that of the host, the terminals have a group that is not mapped here.
    subprocess.run(["mount", "-t", "devpts", "-o", "mode=620,ptmxmode=666", "devpts", "/dev/pts"],
                   check=True)
    tmux_alone()
    use_template()
    a = Qube("a", private=new_private("a", "256M"))
    check("Fedora runs commands", wait_for(lambda: a.runner.poll() is not None or
                                           command("a", "true")[0] == 0, 150)
          and a.runner.poll() is None)
    refuses()
    use_terminal()

    screen, client = open_terminal("a")
    user = pathlib.Path(lockdown.QREXEC, "a").stat().st_uid
    os.kill(processes("-nodefaults")[0], signal.SIGKILL)
    check(f"the VM is killed: {client.wait(30)}", client.returncode == 255)
    screen.shows("  and the program says so", b"the connection to a broke")
    check("  and shows no error of Python", b"Traceback" not in screen.all)
    screen.restored()
    a.ends("the VM is killed", 1, "")
    check(f"  and nothing is left: {alive()} {processes_of(user)} {os.listdir(lockdown.QREXEC)}",
          wait_for(lambda: not (alive() or processes_of(user) or os.listdir(lockdown.QREXEC)), 10))


def holders():
    """Every process that has window memory, and the path of its open file or of its mappings.
    The kernel frees the memory when there is none."""
    found, name = [], "/memfd:anyqube-windows"
    for process in filter(str.isdigit, os.listdir("/proc")):
        folder = pathlib.Path("/proc", process)
        try:
            if name in (folder / "maps").read_text(errors="replace"):
                found.append((int(process), folder / "maps"))
            for number in os.listdir(folder / "fd"):
                with contextlib.suppress(FileNotFoundError):  # it has closed this one
                    if os.readlink(folder / "fd" / number).startswith(name):
                        found.append((int(process), folder / "fd" / number))
        except (FileNotFoundError, ProcessLookupError):  # it has ended
            continue
    return found


def used(file):
    """How much memory of the host this file takes, in MB. That of other programs, which
    changes all the time, does not count."""
    return os.stat(file).st_blocks * 512 >> 20


def window_file(qube):
    """The memory of this qube, as its QEMU has it open: inherited, and opened again."""
    def found():
        return [link for process, link in holders()
                if link.name != "maps" and process in processes("-nodefaults")]
    links = wait_for(found, 20)
    check(f"{qube.name}: one QEMU has the window memory: {links}",
          links and len({link.parts[2] for link in links}) == 1)
    return links[0]


def only_zeros(link):
    """Checks that the memory is new, and returns its header."""
    with open(link, "rb", buffering=0) as file:
        header = os.pread(file.fileno(), 4096, 4096)
        parts = iter(lambda: file.read(window_memory.MB), b"")
        used = [n for n, part in enumerate(parts)
                if any(part[:4096] + part[8192:] if n == 0 else part)]
    check(f"  and it holds only zeros and a header: {used}",
          not used and header.startswith(b"NVDIMM_DAX_INFO\0"))
    return header


IN_FEDORA = """import mmap, os, sys
size = int(open("/sys/bus/dax/devices/dax0.0/size").read())
memory = mmap.mmap(os.open("/dev/dax0.0", os.O_RDWR), size)
sys.stdout.buffer.write(b"%d " % size + memory[:4096] + memory[-4096:])
sys.stdout.flush()
block = sys.stdin.buffer.read()
for at in range(0, size, len(block)):
    memory[at:at + len(block)] = block"""
RESIZE = """import os, sys
file = os.open(sys.argv[1], os.O_RDWR)
size = os.fstat(file).st_size
for change in (lambda: os.ftruncate(file, size - 4096), lambda: os.ftruncate(file, size + 4096),
               lambda: os.fchmod(file, 0o666)):
    try:
        change()
        print("changed")
    except PermissionError:
        print("refused")"""


def share(qube, link, size):
    """Host and Fedora each read what the other wrote. Afterwards all of the memory is in use."""
    mb, start = window_memory.MB, window_memory.START
    first, last, block = os.urandom(4096), os.urandom(4096), os.urandom(mb)
    # Some of it is in use before this test writes: 0 MB on one computer, 8 MB in CI.
    check(f"{qube.name}: unused memory takes little of the host: {used(link)} MB",
          used(link) < size // 4)
    with open(link, "r+b", buffering=0) as file:
        os.pwrite(file.fileno(), first, start)
        os.pwrite(file.fileno(), last, start + size * mb - 4096)
        code, output, error = command(qube.name, f"python3 -c '{IN_FEDORA}'", "--root", data=block)
        found, _, data = output.partition(b" ")
        check(f"{qube.name}: /dev/dax0.0 has {size} MB: {code} {found} {error[-300:]}",
              code == 0 and int(found) == size * mb)
        check("  and Fedora reads what the host wrote", data == first + last)
        file.seek(start)
        check("  and the host reads what Fedora wrote",
              all(file.read(mb) == block for _ in range(size)) and not file.read(1))
    check(f"  and now all of it takes memory of the host: {used(link)} MB", used(link) >= size)


def freed(what, link, stop):
    """Nobody has the memory after stop(). First this test itself keeps it, once as an open file
    and once only mapped, to show that the check notices both."""
    me = os.getpid()
    with open(link, "rb") as file:
        with mmap.mmap(file.fileno(), 4096, prot=mmap.PROT_READ, trackfd=False):
            stop()
            found = wait_for(lambda: {process for process, _ in holders()} == {me}, 10)
            check(f"{what}: only this test still has the memory: {holders()}",
                  found and used(file.fileno()) > 100)
            file.close()
            check("  and it is noticed when only mapped",
                  [(process, path.name) for process, path in holders()] == [(me, "maps")])
    check(f"  and then nobody has it, so it is free again: {holders()}", not holders())


def windows():
    use_template()
    pretend_windows()
    first, second = new_private("a", "256M"), new_private("b", "256M")
    a = Qube("a", private=first, windows=True, label="red", window_memory=130)
    link = window_file(a)
    old = only_zeros(link)
    b = Qube("b", private=second)
    check("Fedora runs commands with and without window memory", wait_for(
        lambda: command("a", "true")[0] == command("b", "true")[0] == 0, 150))
    found = command("b", "ls /dev /sys/bus/nd/devices | grep -E \"dax|pmem|nmem|region\"")
    check(f"b: Fedora has no such device: {found}", found[:2] == (1, b""))
    check("  and QEMU has none", len(processes("-nodefaults")) == 2 and len(
        processes("nvdimm,memdev=windows")) == 1)
    share(a, link, 130)

    own, other = (pathlib.Path(lockdown.QREXEC, name).stat().st_uid - lockdown.FIRST_QREXEC
                  for name in "ab")

    def attempt(identity):
        return subprocess.run([sys.executable, "-c", RESIZE, link], capture_output=True, text=True,
                              check=False, **identity)
    found = attempt(lockdown.identity(own))
    check(f"the user of QEMU cannot resize it or open it to others: {found.stdout.split()}",
          found.stdout.split() == ["refused"] * 3)
    for what, user in (("QEMU of another qube", lockdown.identity(other)),
                       ("QubesDB of another qube", lockdown.daemon_identity(other)),
                       ("qrexec of another qube", lockdown.qrexec_identity(other))):
        found = attempt(user)
        check(f"  and the user of {what} cannot open it",
              not found.stdout and "PermissionError" in found.stderr)

    def stop():
        b.runner.send_signal(signal.SIGTERM)
        a.runner.send_signal(signal.SIGTERM)
        a.ends("SIGTERM", 0, "stopping")
        b.ends("SIGTERM", 0, "stopping")
    freed("a clean stop", link, stop)

    a = Qube("a", private=first, windows=True, label="red")
    link = window_file(a)
    new = only_zeros(link)
    check("  and the header is new", new != old)
    check("Fedora starts again", wait_for(lambda: command("a", "true")[0] == 0, 150))
    share(a, link, 512)
    freed("the runner is killed", link, a.runner.kill)
    check("  and no process of the qube is left", wait_for(lambda: not alive(), 10))

    a = Qube("a", private=first, windows=True, label="red")
    check("  and after a new start the header is new", only_zeros(window_file(a)) not in (old, new))
    a.runner.kill()
    wait_for(lambda: not alive(), 10)

    closed = replaced("qemu-system-x86_64", """[[ $* =~ mem-path=/proc/self/fd/([0-9]+) ]]
eval "exec ${BASH_REMATCH[1]}>&-"
exec REAL "$@"
""")
    third = new_private("c", "256M")
    c = Qube("c", private=third, windows=True, label="red", path=closed)
    c.ends("QEMU cannot use the memory", 1, "can't open backing store", 20)
    check("  and the runner says so too, and the VM never ran", "not started" in c.said()
          and not mounted(third) and not c.log.read_bytes())



def painted(seed, width, height):
    """The rows of a picture as anyqube-draw.py draws it, 4 bytes for each pixel."""
    return [bytearray(b"".join(struct.pack("<I", seed + y // 20 * 256 + x // 20)
                               for x in range(width))) for y in range(height)]


def shows(what, link, *pictures):
    """The host finds these in the memory, each in one piece and with every pixel right."""
    with open(link, "rb") as file:
        memory = file.read()
    places = [memory.find(b"".join(rows), window_memory.START) for rows in pictures]
    check(f"{what}: the host finds {len(places)} pictures, at {places}",
          all(place > 0 and place % 4096 == 0 for place in places))


def draws(what):
    """Starts anyqube-draw.py in the qube and waits until it has drawn."""
    client = subprocess.Popen(["runner/command.py", "a", f"python3 /etc/anyqube-draw.py {what}"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    check(f"a program draws, {what}", client.stdout.readline() == b"done\n")
    return client


OPEN = """import fcntl, os
os.setgroups([])
os.setgid(%s)
os.setuid(65534)
fcntl.flock(os.open("/dev/dax0.0", os.O_RDWR), fcntl.LOCK_EX | fcntl.LOCK_NB)"""


LOAD = """find / -xdev -type f -exec grep -lE "libxen(gnttab|ctrl|vchan)[.]so" {} + |
while read -r file; do
    echo "$file"
    ldd -r "$file" 2>&1 | grep -E "VERS_|xengn.*(undefined|not found)|undefined.*xengn" | sort -u
done
for name in x86_64 i386; do qemu-system-$name --version 2>&1 | head -n 1; done
/usr/bin/qemu-kvm --version 2>&1 | head -n 1"""


def check_programs(name):
    """Every file of the template that names Xen's library, or one of the two that need it, finds
    all it needs in ours."""
    code, output, error = command(name, LOAD, "--root")
    lines = output.decode().splitlines()
    bad = [line for line in lines if not re.fullmatch(r"/\S+|QEMU emulator version .*", line)]
    print("\n".join(lines))
    check(f"{name}: programs that need Xen's library load: {bad} {code} {error}", not bad
          and sum(line.startswith("QEMU emulator") for line in lines) == 3
          and any(line.endswith("/dummyqbs_drv.so") for line in lines))


LIBRARY = """import ctypes
start = ctypes.CDLL("libxengnttab.so.1").xengntshr_open
start.restype = ctypes.c_void_p
print(start(None, 0))"""


def xorg():
    use_template()
    pretend_windows()
    FIX["initrd"] = str(initrd("xorg", lambda etc: shutil.copytree(
        "tests/runner/xorg-files/etc", etc, dirs_exist_ok=True)))
    a = Qube("a", private=new_private("a", "256M"), windows=True, label="red", window_memory=64)
    b = Qube("b", private=new_private("b", "256M"))
    link = window_file(a)
    check("Fedora runs commands with and without window memory", wait_for(
        lambda: command("a", "true")[0] == command("b", "true")[0] == 0, 150))
    check_programs("b")

    def root(name, text):
        code, output, error = command(name, text, "--root")
        return output.decode().strip() or f"{code} {error}"

    def log(name):
        return root(name, "journalctl --sync; journalctl -b -o cat -u anyqube-xorg")
    found = root("a", "stat -c '%a %U %G' /dev/dax0.0")
    check(f"root and the group qubes can open the memory: {found}", found == "660 root qubes")
    group = root("a", "getent group qubes | cut -d: -f3")
    found = [command("a", f"python3 -c '{OPEN % number}'", "--root") for number in (group, 65534)]
    check(f"  the group can, and others cannot: {found}",
          found[0][0] == 0 and b"PermissionError" in found[1][2])
    found = root("b", "systemctl show -P Result qubes-gui-agent")
    check(f"without windows the Qubes agent is skipped: {found}", found == "exec-condition")
    found = root("a", "systemctl is-active qubes-gui-agent")
    check(f"  and with windows it runs: {found}", found == "active")
    root("a", "systemctl stop qubes-gui-agent")  # it has the terminal that the X server needs
    for change, skipped in (("write /qubes-gui-enabled True", False),
                            ("rm /qubes-gui-enabled", True)):
        found = root("b", f"qubesdb-{change} && systemctl stop qubes-gui-agent; systemctl start "
                     "qubes-gui-agent; systemctl show -P Result qubes-gui-agent")
        check(f"  after {change}: {found}", (found.split()[-1] == "exec-condition") == skipped)
    for wrong, path, reason in (
            ("an ordinary file", "/dev/dax0.0", b"is not a device"),
            ("a wrong size", "/sys/bus/dax/devices/dax0.0/size", b"is smaller than")):
        found = command("a", f"echo {1 << 30} > /tmp/wrong; mount --bind /tmp/wrong {path}; "
                        f"python3 -c '{LIBRARY}'; umount {path}", "--root")
        check(f"{wrong} is refused: {found}", found[1] == b"None\n" and reason in found[2])

    for name in "ab":
        root(name, "systemctl start anyqube-xorg")
    check("Xorg runs", wait_for(lambda: command("a", "test -S /tmp/.X11-unix/X0")[0] == 0, 30))
    pid = root("a", "systemctl show -P MainPID anyqube-xorg")
    found = root("a", f"stat -c %U /proc/{pid}; readlink /proc/{pid}/exe")
    check(f"  as the normal user: {found}", found == "user\n/usr/libexec/Xorg")
    found = command("a", f"python3 -c '{OPEN % group}'", "--root")
    check("  and no second program can use the memory", b"BlockingIOError" in found[2])
    check("without the memory Xorg does not start", wait_for(
        lambda: root("b", "systemctl is-active anyqube-xorg") == "failed", 30))
    found = log("b")
    check(f"  and says why: {found[-300:]}", "anyqube: no window memory: /sys/" in found)
    check("  and the qube runs on", command("b", "echo on")[1] == b"on\n")

    old = draws("pictures")
    first, second = painted(0xA10000, 1000, 500), painted(0xB20000, 1000, 300)
    for y in range(100):  # the part that was copied
        second[51 + y][33 * 4:233 * 4] = first[7 + y][110 * 4:310 * 4]
    third = painted(0xC30000, 640, 480)
    shows("three pictures", link, first, second, third)

    full = draws("fill")
    new = command("a", "python3 /etc/anyqube-draw.py pictures")
    check(f"when it is full, a new program ends with an error: {new}",
          new[0] == 1 and b"BadAlloc" in new[2])
    old.stdin.write(b"again\n")
    old.stdin.flush()
    check("  and the old one goes on", old.stdout.readline() == b"done\n")
    shows("  and draws", link, painted(0xD40000, 1000, 500), second, third)
    found = [line for line in log("a").splitlines() if "window memory is full" in line]
    check(f"  and the log says so in one line: {found}", len(found) == 1)
    full.stdin.close()
    check("a program is closed", full.wait(30) == 0)
    new = draws("pictures")
    shows("  and a new one starts again", link, first)
    check("  and it was the same Xorg all the time",
          root("a", "systemctl show -P MainPID anyqube-xorg") == pid)
    for client in old, new:
        client.stdin.close()
        client.wait(30)
    # After its last program the X server resets. It starts its extensions and opens the memory again.
    starts = "grep -c 'Initializing extension MIT-SHM' /home/user/.local/share/xorg/Xorg.0.log"
    check("the X server resets", wait_for(lambda: root("a", starts) == "2", 20))
    draws("pictures")
    check("  and also after its reset",
          root("a", "systemctl show -P MainPID anyqube-xorg") == pid)
    for qube in a, b:
        qube.runner.send_signal(signal.SIGTERM)
        qube.ends("SIGTERM", 0, "stopping")


DISKS.mkdir()
temporary = set(os.listdir("/var/tmp"))
tests = {
    "disks": tiny, "fedora": fedora, "full": full, "qrexec": qrexec,
    "hangs": lambda: with_startup.run(sys.modules[__name__]),
    "messages": lambda: with_messages.run(sys.modules[__name__]),
    "guid": lambda: with_guid.run(sys.modules[__name__]),
    "network": lambda: with_network.run(sys.modules[__name__]),
    "anyqube": lambda: with_anyqube.run(sys.modules[__name__]),
    "terminal": terminal, "windows": windows, "xorg": xorg,
    "xterm": lambda: with_xterm.run(sys.modules[__name__])}
reports.run(tests[sys.argv[1]], check)
left = processes(), set(os.listdir("/var/tmp")) - temporary
check(f"nothing is left: {left}", not any(left))
print("PASS")
