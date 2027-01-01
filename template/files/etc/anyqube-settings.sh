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
for key in /name /qubes-timezone /qubes-vm-type /qubes-vm-persistence /qubes-vm-updateable /qubes-random-seed \
    /qubes-service/meminfo-writer /qubes-service/qubes-update-check /qubes-gui-enabled; do
    value=$(timeout 15 qubesdb-read "$key") && [ -n "$value" ] || stop "the setting $key is missing"
    [ "$key" != /qubes-timezone ] || [ -f "/usr/share/zoneinfo/$value" ] ||
        stop "Fedora does not know the time zone of the host"
done
systemctl --quiet is-active qubes-sysinit.service || stop "qubes-sysinit did not work"

# Fedora sets the layout, LAYOUT+VARIANT+OPTIONS, when its windows start. An unknown one is no
# reason to stop. Each layout is a file, and its variants are named in it.
known() {
    local names kinds n symbols=/usr/share/X11/xkb/symbols
    IFS=, read -ra names <<< "${1%%+*}"
    IFS=+ read -r _ kinds _ <<< "$1"
    IFS=, read -ra kinds <<< "$kinds"
    for n in "${!names[@]}"; do
        [ -f "$symbols/${names[n]}" ] || return
        [ -z "${kinds[n]:-}" ] ||
            grep -Eq "xkb_symbols[[:space:]]+\"${kinds[n]}\"" "$symbols/${names[n]}" || return
    done
}
layout=$(timeout 15 qubesdb-read /keyboard-layout 2> /dev/null) # only with windows
if [ -n "$layout" ] && ! known "$layout"; then
    dmesg --console-off
    # The host shows 200 characters, and a layout can be that long.
    printf '\n%s\n' "ANYQUBE-INIT NOTE The qube uses the American keyboard layout. Fedora does \
not know this one: $layout" > /dev/console
    dmesg --console-on
    qubesdb-write /keyboard-layout us
fi
exit 0
