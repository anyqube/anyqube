# SPDX-License-Identifier: GPL-2.0-or-later
"""Notices when a qube does not take commands after its start. See docs/design.md."""
import os
import time

import lockdown

WAIT = 60  # seconds for qrexec-agent, from the moment when the private disk is ready


class Commands:
    """What to tell the owner about the commands of one qube. If failed is True then, the qube
    must stop."""

    def __init__(self, name):
        self.name, self.failed = name, False
        # The daemon makes this socket when the agent in the qube has answered.
        self.socket = f"{lockdown.QREXEC}/{name}/qrexec.{name}"
        self.ready, self.waited, self.last = False, 0, time.monotonic()

    def news(self, ready, paused):
        """ready: the qube has said that its private disk is ready. paused: the qube stands
        still, and that time does not count."""
        now = time.monotonic()
        self.waited += 0 if paused else now - self.last
        self.last = now
        if self.failed or os.path.exists(self.socket):
            return None
        if ready and not self.ready:
            self.ready, self.waited = True, 0
        if self.ready and self.waited >= WAIT:
            self.failed = True
            return (f"{self.name} does not take commands: its program for them did not start "
                    f"within {WAIT} seconds. The qube is being stopped. Start it again.")
        return None
