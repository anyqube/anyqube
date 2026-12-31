# SPDX-License-Identifier: GPL-2.0-or-later
# Runs at shutdown. The console says little about qrexec-agent, and the log of Fedora is gone
# after the test. So if the agent never got ready, this writes that log to the console.
[ "$(systemctl show -P ActiveEnterTimestampMonotonic qubes-qrexec-agent)" != 0 ] ||
    journalctl --no-pager -b -o short-monotonic > /dev/ttyS0
