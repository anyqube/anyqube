#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Succeeds only where qrexec cannot reach the computer's own qrexec, its services or
# the home directory. On a Qubes computer an agent would otherwise replace the real
# socket, and a client would call the real dom0.
# This script only looks; it is safe to run anywhere. It prints every reason.
set -euo pipefail

safe=1
refuse() { echo "refusing to start qrexec: $1" >&2; safe=0; }

# The first user namespace maps every user; one made by run.sh maps a single user.
read -r _ _ users < /proc/self/uid_map
[ "$users" = 1 ] || refuse "not in a private user namespace"
[ "$(id -u)" != 0 ] || refuse "running as root"
# The kernel gives the first process namespace this fixed number.
[ "$(readlink /proc/self/ns/pid)" != "pid:[4026531836]" ] || refuse "sees all processes"
[ "$(tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' ')" = lo ] || refuse "has a network"
if grep -Eq 'qrexec|qubes' /proc/net/unix; then refuse "sees the sockets of a real qrexec"; fi

private() { mountpoint -q "$1" && [ "$(stat -f -c %T "$1")" = tmpfs ]; }
private /run || refuse "/run is not a private tmpfs"
[ "$(readlink -f /var/run)" = /run ] || refuse "/var/run is not /run"
[ "$(find /run -mindepth 1 2>&1)" = /run/qubes ] || refuse "/run holds more than an empty qubes"
private /var/log || refuse "/var/log is not a private tmpfs"
[ "$(find /var/log -mindepth 1 2>&1)" = /var/log/qubes ] ||
    refuse "/var/log holds more than an empty qubes"
# /dev/xen: the vchan library of a real Qubes would reach dom0 through it.
for dir in /etc/qubes-rpc /usr/local/etc/qubes-rpc /etc/qubes/rpc-config \
    /usr/local/etc/qubes/rpc-config /dev/xen; do
    [ -e "$dir" ] || [ -L "$dir" ] || continue
    private "$dir" && [ -z "$(ls -A "$dir")" ] || refuse "$dir is not private and empty"
done

for dir in "${HOME:-/}" "$(getent passwd "$(id -u)" | cut -d: -f6)"; do
    [ ! -w "$dir" ] || refuse "$dir is writable"
done
# The home directory can have a second path, such as /rw/home on Qubes.
writable=
while read -r _ _ _ _ where options _; do
    case $options,$where in
        rw,*,/run | rw,*,/var/log | rw,*,/tmp | rw,*,/proc) ;;
        rw,*) writable+=" $where" ;;
    esac
done < /proc/self/mountinfo
[ -z "$writable" ] || refuse "writable:$writable"
private /tmp && [ -z "$(ls -A /tmp)" ] || refuse "/tmp is not private and empty"

[ "$safe" = 1 ]
