#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Fails if /rw or /home is temporary or read-only, whatever the cause is.
disk=$(readlink -f /dev/xvdb)
for dir in /rw /home; do
    source=$(findmnt --noheadings --nofsroot --output SOURCE --mountpoint "$dir")
    [ "$source" != "$disk" ] || [ ! -w "$dir" ] || continue
    dmesg --console-off # a kernel message could split the line
    printf '\n%s\n' "ANYQUBE-INIT FAIL $dir is not on the private disk, or is read-only." \
        > /dev/console
    exit 1
done
