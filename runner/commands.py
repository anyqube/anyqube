# SPDX-License-Identifier: GPL-2.0-or-later
"""Notices when a qube does not take commands after its start. See docs/design.md."""
import os
import time

import lockdown

WAIT = 60  # seconds for qrexec-agent, from the moment when the private disk is ready
READY_WAIT = 600  # seconds for the private disk; a repair can take long


class Commands:
    """What to tell the owner about the commands of one qube. If failed is True then, the qube
    must stop."""

    def __init__(self, name):
        self.name, self.failed, self.told = name, False, False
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
        if not self.ready and not self.told and self.waited >= READY_WAIT:
            self.told = True
            # Not stopped: a repair does not notice the power button, and would be cut off.
            return (f"{self.name} has not said within {READY_WAIT} seconds that its private disk "
                    "is ready. A long repair can be the cause, so the qube is not stopped")
        return None
