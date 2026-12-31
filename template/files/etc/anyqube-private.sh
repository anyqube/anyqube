#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Stops it if /rw or /home is temporary or read-only, whatever the cause.
# If all is well, it tells the runner, which then waits only a short time for qrexec-agent.
disk=$(readlink -f /dev/xvdb)
for dir in /rw /home; do
    source=$(findmnt --noheadings --nofsroot --output SOURCE --mountpoint "$dir")
    [ "$source" != "$disk" ] || [ ! -w "$dir" ] || continue
    dmesg --console-off # a kernel message could split the line
    printf '\n%s\n' "ANYQUBE-INIT FAIL $dir is not on the private disk, or is read-only." \
        > /dev/console
    systemctl reboot --force # a reset ends the VM, and boot.sh counts it as an error
    sleep infinity # until the VM is off, so that nothing that waits for this service starts
done
dmesg --console-off
printf '\n%s\n' "ANYQUBE-INIT READY" > /dev/console
dmesg --console-on
exit 0 # the disk is fine, also if that line could not be written
