# SPDX-License-Identifier: GPL-2.0-or-later
"""Ends passt when the runner has ended in any way, and only then lets the firewall rule go.

The argument is the pidfd of passt. The input is a pipe from the runner, which sends nothing.
This process and the runner hold the input of the nft that owns the rule. That nft ends when
both have ended. See docs/design.md."""
import os
import select
import signal
import sys

passt = int(sys.argv[1])
os.read(0, 1)
try:
    signal.pidfd_send_signal(passt, signal.SIGKILL)
except ProcessLookupError:
    sys.exit()
select.select([passt], [], [])  # until it has really ended
