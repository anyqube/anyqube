# SPDX-License-Identifier: GPL-2.0-or-later
"""Knows whether a qube with disks still starts, and whether it takes commands. See
docs/design.md."""
import os
import time

import lockdown

WAIT = 60  # seconds for qrexec-agent, from the moment when the private disk is ready
STOPPING = "stopping the VM as soon as Fedora can. A disk check may be running. "


def next_press(kills):
    """What the next Ctrl-C does with a qube that stops. After a helper ended, or after another
    signal while the qube still starts, the first Ctrl-C only brings the other text."""
    return ("The next Ctrl-C kills the qube at once and can lose files" if kills else
            "The next Ctrl-C does not kill the qube yet. The one after it does, and can lose files")


class Startup:
    """The start of one qube. Until ready_at is set, only the user may kill it. If failed is
    True, it takes no commands and must stop."""

    def __init__(self, name):
        self.name, self.ready_at, self.answered, self.failed = name, None, False, False
        # The daemon makes this socket when the agent in the qube has answered.
        self.socket = f"{lockdown.QREXEC}/{name}/qrexec.{name}"
        self.began = self.last = time.monotonic()
        self.waited, self.minutes = 0, 0
        self.interrupts = []  # when the user pressed Ctrl-C

    def killed(self):
        """Whether the user pressed Ctrl-C again. A closed terminal sends other signals, and one
        Ctrl-C can arrive several times at once."""
        return bool(self.interrupts) and self.interrupts[-1] - self.interrupts[0] > 1

    def news(self, line, paused, stopping):
        """What to tell the owner. line: the qube has said that its private disk is ready. That
        line can get lost, so an answer of the agent counts too. paused: the qube stands still,
        and that time does not count."""
        now = time.monotonic()
        self.waited += 0 if paused else now - self.last
        self.last = now
        self.answered = self.answered or os.path.exists(self.socket)
        if self.ready_at is None:
            if line or self.answered:
                self.ready_at, self.waited = now, 0
            elif not paused and (minutes := int(now - self.began) // 60) > self.minutes:
                self.minutes = minutes
                return (f"{self.name} is still starting, for {minutes} minute{'s'[:minutes > 1]}. "
                        + (next_press(bool(self.interrupts)) if stopping else "Ctrl-C stops it"))
        elif not (self.answered or stopping or self.failed) and self.waited >= WAIT:
            self.failed = True
            return (f"{self.name} does not take commands: its program for them did not start "
                    f"within {WAIT} seconds. The qube is being stopped. Start it again.")
        return None
