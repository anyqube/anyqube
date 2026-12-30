#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: private.sh VAR_TMP OWNER COMMAND...
# Runs COMMAND in this repository as root, with a private /run and /var/log, QubesDB in PATH,
# and no sight of other processes. Must be started as root. See tests/qubesdb/guard.sh.
# VAR_TMP is a directory to use as /var/tmp. OWNER is the UID:GID of a person whose files
# COMMAND may use. Both can be empty.
set -euo pipefail
cd "$(dirname "$0")/../.."

# The users of the VMs, those of the daemons and the group kvm must exist in the namespace, not only root.
vms="$((0x70000000)) $((0x70000000)) 131072"
kvm=$(getent group kvm | cut -d: -f3) || { echo "this computer has no group kvm" >&2; exit 1; }
# guard.sh wants the line with only root first.
users="0 0 1"$'\n'"$vms"
groups="0 0 1"$'\n'"$kvm $kvm 1"$'\n'"$vms"
if [ -n "$2" ]; then
    users+=$'\n'"${2%:*} ${2%:*} 1"
    groups+=$'\n'"${2#*:} ${2#*:} 1"
fi
# /mnt: root in the inner namespace may not look into a private home directory.
# shellcheck disable=SC2016
exec unshare --mount bash -euc '
    mount --bind "$1" /mnt
    [ -z "$6" ] || mount --bind "$6" /var/tmp
    cd /mnt
    # unshare of Ubuntu 24.04 cannot map several ranges, so this side writes them (in one write).
    (
        until env printf "%s\n" "$5" > /proc/$$/gid_map; do sleep 0.01; done
        env printf "%s\n" "$4" > /proc/$$/uid_map
    ) 2>/dev/null &
    exec unshare --user \
        bash -c "until grep -q . /proc/self/uid_map; do sleep 0.01; done; exec \"\$@\"" - \
        unshare --mount --pid --fork --kill-child --mount-proc \
        env PATH="/mnt/$2/daemon:/mnt/$2/client:$3" \
            LD_LIBRARY_PATH="/mnt/build:/mnt/$2/client" bash -euc "
        for dir in /run /var/log; do
            mount -t tmpfs tmpfs \$dir
            mkdir \$dir/qubes
            mount -t tmpfs tmpfs \$dir/qubes
        done
        tests/qubesdb/guard.sh
        exec \"\$@\"" - "${@:7}"' - "$PWD" build/qubesdb/src "$PATH" "$users" "$groups" "$1" "${@:3}"
