#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs commands.py, qrexec's own socket tests and check.py with our vchan library. All run
# in private namespaces where the computer is read-only. See guard.sh.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)

sockets() { ls -li /var/run/qubes/ 2>/dev/null || echo none; }

if [ "$(id -u)" = 0 ]; then
    echo "do not run this as root" >&2
    exit 1
fi
if reasons=$("$here/guard.sh" 2>&1); then
    echo "FAIL: the guard would allow qrexec on this computer itself" >&2
    exit 1
fi
printf 'On this computer itself the guard says:\n%s\n' "$reasons"

before=$(sockets)
status=0
# shellcheck disable=SC2016
timeout 600 unshare --user --map-root-user --mount --net --pid --fork --kill-child \
    env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME="$HOME" USER="$(id -un)" \
        PYTHONDONTWRITEBYTECODE=1 bash --norc -euc '
        # Back to the normal user, who cannot undo the mounts. qrexec uses PAM as root.
        user() { unshare --user --map-user="$2" --map-group="$3" "${@:4}"; }
        # Each step alone must not be enough.
        still_refuses() {
            if user "$@" "$1/guard.sh" 2>/dev/null; then
                echo "FAIL: guard, line $BASH_LINENO" >&2
                exit 1
            fi
        }
        ip link set lo up # some tests of qrexec use TCP
        mount -n -t proc proc /proc
        still_refuses "$@"
        for dir in /run /var/log; do
            mount -n -t tmpfs tmpfs "$dir"
            mkdir "$dir/qubes"
            still_refuses "$@"
        done
        # The tests of qrexec expect that sh is bash, as on Fedora. Ubuntu has dash.
        mount -n --bind /bin/bash "$(readlink -f /bin/sh)"
        # mount_setattr(AT_FDCWD, "/", AT_RECURSIVE, MOUNT_ATTR_RDONLY): older mount
        # programs, such as that of Ubuntu 24.04, cannot make every mount read-only at once.
        python3 -Ic "import ctypes, struct
rdonly = struct.pack(\"4Q\", 1, 0, 0, 0)
assert not ctypes.CDLL(None).syscall(442, -100, b\"/\", 0x8000, rdonly, 32)"
        for dir in /proc /run /var/log; do mount -n -o remount,bind,rw "$dir"; done
        still_refuses "$@"
        for dir in /etc/qubes-rpc /usr/local/etc/qubes-rpc /etc/qubes/rpc-config \
            /usr/local/etc/qubes/rpc-config /dev/xen; do
            if [ -d "$dir" ]; then mount -n -t tmpfs -o ro tmpfs "$dir"; fi
        done
        still_refuses "$@"
        mount -n -t tmpfs tmpfs /tmp
        cd /
        user "$@" bash --norc -euc "
            \"\$1/guard.sh\"; python3 \"\$1/commands.py\"
            \"\$1/guard.sh\"; exec python3 \"\$1/check.py\"" - "$1"
    ' - "$here" "$(id -u)" "$(id -g)" || status=$?
after=$(sockets)
if [ "$before" != "$after" ]; then
    printf 'FAIL: the sockets of this computer changed\n%s\n%s\n' "$before" "$after" >&2
    exit 1
fi
printf 'Sockets of this computer before and after, unchanged:\n%s\n' "$after"
exit "$status"
