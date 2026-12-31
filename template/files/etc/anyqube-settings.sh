#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM before the private disk is mounted. Fails, which resets the VM, if a setting
# from the host is missing.
stop() {
    dmesg --console-off # a kernel message could split the line
    printf '\n%s\n' "ANYQUBE-INIT FAIL $1. The private disk was not mounted." > /dev/console
    exit 1
}
systemctl --quiet is-active qubes-db.service || stop "no settings: QubesDB did not start"
for key in /name /qubes-timezone /qubes-vm-type /qubes-vm-persistence /qubes-random-seed \
    /qubes-service/meminfo-writer /qubes-gui-enabled; do
    value=$(timeout 15 qubesdb-read "$key") && [ -n "$value" ] || stop "the setting $key is missing"
    [ "$key" != /qubes-timezone ] || [ -f "/usr/share/zoneinfo/$value" ] ||
        stop "Fedora does not know the time zone of the host"
done
systemctl --quiet is-active qubes-sysinit.service || stop "qubes-sysinit did not work"
