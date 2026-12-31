# SPDX-License-Identifier: GPL-2.0-or-later
"""The part "hangs" of check_disks.py: qubes that take no commands, or only late."""
import re
import signal
import subprocess
import time

REPAIR = 70  # seconds, more than the runner waits for the agent
SHORT = 20  # seconds in place of the 5 minutes for windows and the 90 seconds for a stop
SLOW = f"""#!/bin/bash
[ -e /etc/anyqube-slept ] || sleep {REPAIR}
touch /etc/anyqube-slept
exec -a fsck.ext4 /etc/anyqube-fsck "$@"
"""


def slow_check(base, etc, script):
    """Puts this script in front of the program that repairs the private disk, the real one of the
    template."""
    table = subprocess.check_output(["partx", "-g", "-o", "START", "-n", "3",
                                     base.FIX["template"]], text=True)
    # All names of this program are one file, which the script replaces. So keep a copy.
    subprocess.run(["debugfs", "-R", f"dump /usr/sbin/e2fsck {etc}/anyqube-fsck",
                    f"{base.FIX['template']}?offset={int(table) * 512}"], check=True)
    (etc / "anyqube-fsck").chmod(0o755)
    program = etc.parent / "usr/sbin/fsck.ext4"
    program.parent.mkdir(parents=True)
    program.write_text(script, encoding="utf-8")
    program.chmod(0o755)


def run(base):  # pylint: disable=too-many-locals
    check, Qube = base.check, base.Qube
    base.use_template()

    def hangs(etc):
        """systemd starts the agent, which never says that it is ready, as in issue 71."""
        folder = etc / "systemd/system/qubes-qrexec-agent.service.d"
        folder.mkdir()
        (folder / "50_test.conf").write_text(
            "[Service]\nExecStart=\nExecStart=/usr/bin/sleep infinity\n", encoding="utf-8")

    first, second = base.new_private("a", "256M"), base.new_private("b", "256M")
    subprocess.run(["debugfs", "-w", "-f", "-", second], check=True, capture_output=True,
                   input=b"write AGENTS.md lost-file\nclri lost-file\n")
    base.pretend_windows()
    # Windows also come only after the check.
    program = base.RUN / "pretended/qubes-guid"
    program.write_text(program.read_text().replace(
        "exec sleep", f"touch guid-booting.$3; sleep {REPAIR + 5}; rm guid-booting.$3\nexec sleep")
        .replace("touch /run", "cd /run/qubes; touch /run"), encoding="utf-8")
    quick = base.RUN / "quick.py"
    quick.write_text("#!/usr/bin/env python3\nimport runpy, sys\nsys.path.insert(0, '/mnt/runner')\n"
                     f"import guid, qemu\nguid.WAIT = qemu.STOP_SECONDS = {SHORT}\n"
                     "runpy.run_path('/mnt/runner/run.py', run_name='__main__')\n", encoding="utf-8")
    quick.chmod(0o755)
    late = {"program": quick, "initrd": base.initrd("slow", lambda etc: slow_check(base, etc, SLOW)), "windows": True, "label": "red",
            "window_memory": 64}
    third = base.new_private("c", "256M")
    began = time.monotonic()
    b, c = Qube("b", private=second, **late), Qube("c", private=third, **late)
    a = Qube("a", private=first)
    time.sleep(15)  # Linux has started, and the check runs
    for number in signal.SIGINT, signal.SIGHUP, signal.SIGHUP:  # the last two: a closed terminal
        c.runner.send_signal(number)
        time.sleep(2)
    asked = time.monotonic() - began
    check(f"c: asked to stop during its check, after {asked:.0f} s", asked < REPAIR - SHORT)
    check("  and the runner says what the next Ctrl-C does", "A disk check may be running. The next "
          "Ctrl-C kills the qube at once and can lose files" in c.said())
    wrote = base.worked(a)[1]
    a.runner.send_signal(signal.SIGTERM)
    a.ends("SIGTERM", 0, "stopping")

    c.ends("a stop during the check", 0, "stopping", 150)
    check(f"  only after the check, and cleanly: {time.monotonic() - began:.0f} s",
          time.monotonic() - began > REPAIR and not base.needs_recovery(third))

    a = Qube("a", private=first, initrd=base.initrd("hangs", hangs))
    found, again = base.worked(a)
    check("the agent hangs, and the file in /home is there", found == wrote)
    a.ends("its agent hangs", 1, "a does not take commands: its program for them did not start "
           "within 60 seconds. The qube is being stopped. Start it again.\n")
    check("  and it was stopped cleanly", "stopped cleanly because it does not take commands"
          in a.said() and not base.needs_recovery(first))
    check("  and shows no failure of the stop", "FAILED" not in a.said())
    check("  and the console has the journal of Fedora", "qubes-qrexec-agent.service: start "
          "operation timed out" in a.log.read_text(errors="replace"))

    a = Qube("a", private=first)
    check("the file written before the stop is there at the next start",
          base.worked(a)[0] == again)
    for qube in a, b:
        check(f"{qube.name}: takes commands", base.wait_for(
            lambda qube=qube: qube.runner.poll() is not None or
            base.command(qube.name, "true")[0] == 0, 150) and qube.runner.poll() is None)
    # Longer than the runner waits: a qube that it wrongly stops must have the time for that.
    time.sleep(max(0, began + REPAIR + 65 - time.monotonic()))
    check(f"b: its repair took over {REPAIR} seconds, and it runs without the message: "
          f"{b.said()!r}", b.runner.poll() is None and "has been repaired" in b.said()
          and "does not take commands" not in b.said())
    check("  and the runner said that it was still starting",
          b.said().count("b is still starting, for 1 minute. Ctrl-C stops it\n") == 1)
    a.runner.send_signal(signal.SIGTERM)
    a.ends("SIGTERM", 0, "stopping")
    again = subprocess.run(["runner/run.py", base.RUN / "b"], capture_output=True, text=True,
                           check=False)
    advice = re.search("already running. If it hangs, .*: sudo (fuser .*)", again.stderr)
    check(f"a second start says how to end the qube: {again.stderr}", advice)
    subprocess.run(advice[1].split(), check=True, capture_output=True)
    check("  and that ends everything of it", base.wait_for(lambda: not base.alive(), 10))
