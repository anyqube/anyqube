# SPDX-License-Identifier: GPL-2.0-or-later
"""Reads the lines that fedora-files/etc/anyqube-work.sh writes to the console, again and again.
run() sees to it that a test that breaks keeps its logs."""
import re
import time
import traceback

WORK = r"^ANYQUBE-WORK (nothing|[0-9a-f-]{36}) ([0-9a-f-]{36})\s"


def work(log):
    """The match of the first complete report about the file in /home."""
    return re.search(WORK, log.read_text(errors="replace"), re.MULTILINE)


def has_line(log, line, seconds=10):
    """Waits until the log has exactly this line. The login service writes to the same console,
    so one report can be broken. The next one has the same values, so a wrong one stays wrong."""
    end = time.monotonic() + seconds
    while line not in log.read_text(errors="replace").replace("\r", "").split("\n"):
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


def run(test, check):
    """Runs a part of check_disks.py. It can also end with an error of Python, such as a command
    that never returns. That must go through check() too, which keeps the logs."""
    try:
        test()
    except Exception as error:  # pylint: disable=broad-exception-caught
        traceback.print_exc()
        check(f"the test itself ends without an error: {error!r}", False)
