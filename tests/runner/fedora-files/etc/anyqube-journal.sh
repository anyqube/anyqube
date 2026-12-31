# SPDX-License-Identifier: GPL-2.0-or-later
# Runs at shutdown. The console says little about qrexec-agent, and the log of Fedora is gone
# after the test. So if the agent never got ready, this writes that log to the console.
# First what matters most: a slow computer may not write all of it in time. Fedora also logs
# thousands of messages of SELinux, which are left out.
[ "$(systemctl show -P ActiveEnterTimestampMonotonic qubes-qrexec-agent)" != 0 ] || {
    journalctl --no-pager -b -o short-monotonic -u qubes-qrexec-agent
    journalctl --no-pager -b -o short-monotonic | grep -vE ' audit(\[[0-9]+\])?: '
} > /dev/ttyS0
