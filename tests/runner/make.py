# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs "make" in a terminal, as a new user does. It must end without an answer from anyone,
and a second one must do nothing. If build/ is empty, this also unpacks the template."""
import os
import pty
import select
import signal
import subprocess
import sys
import time

LIMIT = 600  # seconds; a question would wait for ever
# As if no other make had started this one. PACKAGES stays.
CLEAN = {k: v for k, v in os.environ.items() if k not in ("MAKELEVEL", "MAKEFLAGS", "MFLAGS")}


def make():
    """What make wrote. Ends this test if make fails or does not end."""
    ours, terminal = pty.openpty()
    child = subprocess.Popen(["make"], stdin=terminal, stdout=terminal, stderr=terminal,
                             start_new_session=True, env={**CLEAN, "LC_ALL": "C"})
    os.close(terminal)
    text, end = b"", time.monotonic() + LIMIT
    while select.select([ours], [], [], max(0, end - time.monotonic()))[0]:
        try:
            data = os.read(ours, 65536)
        except OSError:  # every process has closed the terminal
            break
        os.write(1, data)
        text += data
    else:
        os.killpg(child.pid, signal.SIGKILL)
        sys.exit(f"\nFAIL: make did not end within {LIMIT} seconds. Does it ask something?")
    if child.wait():
        sys.exit(f"FAIL: make ended with {child.returncode}")
    return text.decode(errors="replace").splitlines()


make()
again = make()
if len(again) != 1 or "Nothing to be done for 'all'" not in again[0]:
    sys.exit("FAIL: the second make did something")
print("ok: make ends in a terminal without a question, and a second one does nothing")
