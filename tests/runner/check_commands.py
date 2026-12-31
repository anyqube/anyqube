# SPDX-License-Identifier: GPL-2.0-or-later
"""The part "hangs" of check_disks.py: qubes that take no commands, or only late."""
import signal
import subprocess
import time

REPAIR = 70  # seconds, more than the runner waits for the agent
SLOW = f"""#!/bin/bash
[ -e /etc/anyqube-slept ] || sleep {REPAIR}
touch /etc/anyqube-slept
exec -a fsck.ext4 /etc/anyqube-fsck "$@"
"""


def run(base):
    check, Qube = base.check, base.Qube
    base.use_template()

    def hangs(etc):
        """systemd starts the agent, which never says that it is ready, as in issue 71."""
        folder = etc / "systemd/system/qubes-qrexec-agent.service.d"
        folder.mkdir()
        (folder / "50_test.conf").write_text(
            "[Service]\nExecStart=\nExecStart=/usr/bin/sleep infinity\n", encoding="utf-8")

    def slow(etc):
        """The repair of the private disk takes long. It is the real one of the template."""
        table = subprocess.check_output(["partx", "-g", "-o", "START", "-n", "3",
                                         base.FIX["template"]], text=True)
        # All names of this program are one file, which the script replaces. So keep a copy.
        subprocess.run(["debugfs", "-R", f"dump /usr/sbin/e2fsck {etc}/anyqube-fsck",
                        f"{base.FIX['template']}?offset={int(table) * 512}"], check=True)
        (etc / "anyqube-fsck").chmod(0o755)
        program = etc.parent / "usr/sbin/fsck.ext4"
        program.parent.mkdir(parents=True)
        program.write_text(SLOW, encoding="utf-8")
        program.chmod(0o755)

    first, second = base.new_private("a", "256M"), base.new_private("b", "256M")
    subprocess.run(["debugfs", "-w", "-f", "-", second], check=True, capture_output=True,
                   input=b"write AGENTS.md lost-file\nclri lost-file\n")
    began = time.monotonic()
    b = Qube("b", private=second, initrd=base.initrd("slow", slow))
    a = Qube("a", private=first)
    wrote = base.worked(a)[1]
    a.runner.send_signal(signal.SIGTERM)
    a.ends("SIGTERM", 0, "stopping")

    a = Qube("a", private=first, initrd=base.initrd("hangs", hangs))
    found, again = base.worked(a)
    check("the agent hangs, and the file in /home is there", found == wrote)
    a.ends("its agent hangs", 1, "a does not take commands: its program for them did not start "
           "within 60 seconds. The qube is being stopped. Start it again.\n")
    check("  and it was stopped cleanly", "stopped cleanly because it does not take commands"
          in a.said() and not base.needs_recovery(first))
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
    for qube in a, b:
        qube.runner.send_signal(signal.SIGTERM)
        qube.ends("SIGTERM", 0, "stopping")
