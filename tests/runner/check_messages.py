# SPDX-License-Identifier: GPL-2.0-or-later
"""The part "messages" of check_disks.py: what the runner shows of the start of a qube."""
import re
import signal
import subprocess

import check_startup

CHECK = 25  # seconds
# The relabeling is the real one of Qubes OS. It is too fast for this test, so it waits first.
WAIT = 45
SLOW = f"""#!/bin/bash
if [ ! -e /etc/anyqube-slept ]; then
    for n in {{1..{CHECK}}}; do echo "1 $n {2 * CHECK} anyqube-private" >&"$4"; sleep 1; done
fi
touch /etc/anyqube-slept
exec -a fsck.ext4 /etc/anyqube-fsck "$@"
"""
RELABEL = f"""[Service]
ExecStart=
ExecStart=/bin/bash -c 'sleep {WAIT}; exec /usr/lib/qubes/init/relabel-rw.sh'
"""
FILE = "/home/user/no-label"


def run(base):
    check, Qube = base.check, base.Qube
    base.use_template()

    def relabel(etc):
        folder = etc / "systemd/system/qubes-relabel-rw.service.d"
        folder.mkdir()
        (folder / "50_test.conf").write_text(RELABEL, encoding="utf-8")

    def rows(qube):
        return [line for line in qube.said().splitlines() if line.startswith(f"{qube.name} | ")]

    def ready(qube, seconds=150):
        text = f"{qube.name} is ready and takes commands\n"
        check(f"{qube.name}: the runner says that it is ready", base.wait_for(
            lambda: qube.runner.poll() is not None or text in qube.said(), seconds)
            and qube.runner.poll() is None)
        found = base.command(qube.name, "true")
        check(f"  and it takes commands: {found}", found[0] == 0)

    def variables(qube):
        """Those of a command and of the programs of the user, without what each start changes."""
        text = base.command(qube.name, "env; systemctl --user show-environment")[1].decode()
        return sorted(line for line in text.splitlines() if not re.search("SESSION_ID=|^QREXEC_AGENT_PID=", line))

    def label():
        return subprocess.run(["debugfs", "-R", f"ea_get {FILE} security.selinux", third],
                              capture_output=True, text=True, check=True).stdout

    first, second, third = (base.new_private(name, "256M") for name in "abc")
    # Like a disk that was in use: on one without usrlocal, qubes-mount-dirs.service already writes
    # the labels, and qubes-relabel-rw.service has nothing to do.
    subprocess.run(["debugfs", "-w", "-f", "-", third], check=True, capture_output=True,
                   input=b"mkdir usrlocal\nmkdir home\ncd home\nmkdir user\n"
                   b"sif user uid 1000\nsif user gid 1000\ncd user\nwrite AGENTS.md no-label\n")
    check(f"a file has no label: {label()!r}", "_t" not in label())
    a = Qube("a", private=first)
    b = Qube("b", private=second, initrd=base.initrd(
        "check", lambda etc: check_startup.slow_check(base, etc, SLOW)))
    c = Qube("c", private=third, initrd=base.initrd("relabel", relabel))

    ready(a)
    check(f"a normal start shows only a few lines: {rows(a)}", len(rows(a)) <= 3)
    before, new = rows(a), variables(a)
    # Both would ask the host, 10 seconds and 5 minutes after the start.
    for timer in "qubes-sync-time.timer", "qubes-update-check.timer":
        found = base.command("a", f"systemctl is-active {timer}")[1]
        check(f"  {timer} is off: {found}", found == b"inactive\n")
    base.wait_for(lambda: float(base.command("a", "cut -d ' ' -f 1 /proc/uptime")[1]) > 15, 20)
    found = base.command("a", "systemctl list-units --state=failed --plain --no-legend")[:2]
    check(f"  no unit has failed: {found}", found == (0, b""))
    a.runner.send_signal(signal.SIGTERM)
    a.ends("SIGTERM", 0, "stopping")
    check("  and none after it was ready", rows(a) == before)
    found = [line for line in a.said().splitlines() if line not in before]
    check(f"  and nothing else but the start and the stop: {found}", len(found) == 2
          and found[0] == "a is ready and takes commands" and found[1].startswith("stopping the VM"))

    old = base.RUN / "old.py"  # a runner without the options for the messages
    old.write_text("#!/usr/bin/env python3\nimport runpy, sys\nsys.path.insert(0, '/mnt/runner')\n"
                   "import disks\nfull = disks.kernel_options()\ndisks.kernel_options = lambda: ["
                   "word for word in full if 'status' not in word and 'TERM' not in word]\n"
                   "runpy.run_path('/mnt/runner/run.py', run_name='__main__')\n", encoding="utf-8")
    old.chmod(0o755)
    a = Qube("a", private=first, program=old)
    ready(a)
    found = variables(a)
    check(f"programs of the user have the same variables as without the options: "
          f"{set(new) ^ set(found)}", len(new) > 5 and new == found)

    ready(b)
    found = re.findall(r"^b \| checking the private disk: step 1 of 5, (\d+) %$", b.said(), re.M)
    check(f"a long check shows its progress, every 10 seconds: {found}",
          len(found) == 2 and int(found[0]) + 15 <= int(found[1]) <= int(found[0]) + 25)
    ready(c)
    found = re.findall(r"^c \| waiting for Relabel /rw and /home \((\d+)s / no limit\)$",
                       c.said(), re.M)
    check(f"a slow relabeling shows its name and time: {rows(c)}", found)
    check("  at most every 10 seconds", all(
        int(new) - int(old) >= 9 for old, new in zip(found, found[1:])))
    sent = c.log.read_text(errors="replace").count("A start job is running for Relabel")
    check(f"  though Fedora says it {sent} times", sent > 5 * len(found))
    for qube in b, c:
        check(f"{qube.name}: nobody asks for the time", "ClockVM" not in qube.log.read_text(
            errors="replace") and "refused" not in qube.said())
    for qube in a, b, c:
        qube.runner.send_signal(signal.SIGTERM)
    for qube in a, b, c:
        qube.ends("SIGTERM", 0, "stopping")
    check(f"  and it wrote the labels: {label()!r}", "user_home_t" in label())
