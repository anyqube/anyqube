#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Refuses every Qubes computer. The runner needs root, so tests/qrexec/guard.sh cannot allow
# it, and here a qrexec program must not even come near the real one. Used by run.sh, in
# addition to tests/qubesdb/guard.sh. This script only looks; it is safe to run anywhere.
set -euo pipefail

safe=1
refuse() { echo "refusing to start the runner with qrexec: $1" >&2; safe=0; }
for path in /dev/xen /proc/xen /etc/qubes-rpc /etc/qubes /etc/qubes-release /usr/lib/qubes \
    /var/run/qubes /var/run/qubes-service; do
    if [ -e "$path" ] || [ -L "$path" ]; then refuse "this is a Qubes computer: it has $path"; fi
done
[ "$(cat /sys/hypervisor/type 2>/dev/null)" != xen ] || refuse "this computer runs on Xen"
# grep must be able to read the list: a failure is not the same as "no sockets".
sockets=$(cat /proc/net/unix)
if grep -Eq 'qrexec|qubes' <<< "$sockets"; then refuse "it has sockets of QubesDB or qrexec"; fi
[ "$safe" = 1 ]
