#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Lets qubes-guid show the windows of a pretended qube. "make test-windows" builds it first.
#   run.sh          on a virtual screen, and checks every pixel
#   run.sh attacks  on a virtual screen, with a hostile qube
#   run.sh desktop  on your own desktop, until you close its two normal windows
# It runs in namespaces with its own /run and /tmp, its own processes and no network. They are gone
# when it ends, also after SIGKILL. So it never touches /run/qubes of this computer.
set -euo pipefail
cd "$(dirname "$0")/../.."

for file in /etc/qubes-release /usr/share/qubes /dev/xen; do
    [ ! -e "$file" ] || { echo "refusing to run on a Qubes computer" >&2; exit 1; }
done
arguments=(check.py "" "") seconds=300
[ "${1:-}" != attacks ] || arguments=(attacks.py "" "")
if [ "${1:-}" = desktop ]; then
    [ "$(id -u)" != 0 ] || { echo "run this as the user of the desktop" >&2; exit 1; }
    [[ ${DISPLAY:-} =~ ^:([0-9]+)(\.[0-9]+)?$ ]] || { echo "DISPLAY is not a local screen" >&2; exit 1; }
    arguments=(desktop.py "/tmp/.X11-unix/X${BASH_REMATCH[1]}" "${XAUTHORITY:-$HOME/.Xauthority}"
        "$DISPLAY" "$(id -u)")
    seconds=7200
fi

as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)
# /mnt: the users of the test may not look into a private home directory.
# Root here is root of the computer. So the test keeps only what it needs to start programs as
# other users and to end them.
# shellcheck disable=SC2016
"${as_root[@]}" timeout --foreground -s KILL "$seconds" \
    unshare --mount --net --pid --ipc --fork --kill-child --mount-proc bash -euc '
        test=$2 socket=$3 cookie=
        [ -z "$4" ] || cookie=$(base64 -w0 "$4")
        mount --bind "$1" /mnt
        mount -o remount,bind,ro /mnt
        mount -t tmpfs -o mode=755 tmpfs /run
        if [ -n "$socket" ]; then
            touch /run/socket
            mount --bind "$socket" /run/socket
        fi
        mount -t tmpfs tmpfs /tmp
        mkdir -m 1777 /tmp/.X11-unix
        if [ -n "$socket" ]; then
            touch "$socket"
            mount --bind /run/socket "$socket"
            mount -o remount,bind,ro "$socket"
            umount /run/socket
            (umask 077; base64 -d <<< "$cookie" > /run/cookie)
        fi
        # It would ask what to do about some attacks, and wait for an answer.
        [ ! -e /usr/bin/zenity ] || [ -n "$socket" ] || mount --bind /dev/null /usr/bin/zenity
        cd /mnt
        shift 4
        setpriv --no-new-privs --inh-caps=-all \
            --bounding-set=-all,+setuid,+setgid,+chown,+fowner,+dac_override,+kill \
            env -i PATH=/usr/bin:/bin LC_ALL=C.UTF-8 LD_LIBRARY_PATH=/mnt/build:/mnt/build/windows \
            /usr/bin/python3 -Bu "tests/windows/$test" "$@"' - "$PWD" "${arguments[@]}"
