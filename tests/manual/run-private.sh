#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: sudo unshare --mount --pid --fork --kill-child --mount-proc run-private.sh SETTINGS LOG
# The scripts in this folder start a qube with this. It runs as root, in a private space: the
# computer's own /run and /var/log are out of reach. It stops the qube when its input closes,
# so also when the script that started it is gone. When it ends, the kernel ends all it started.
set -euo pipefail
cd "$(dirname "$0")/../.."
tests/manual/refuse-on-qubes.sh
[ $$ = 1 ] || { echo "$0 must be started with unshare, see its first lines" >&2; exit 2; }
umask 022

for dir in /run /var/log; do
    mount -t tmpfs -o mode=755 tmpfs "$dir"
    mkdir "$dir/qubes"
done
# QubesDB does not run as root, so it cannot read a private home directory.
mkdir /run/programs
cp build/libvchan.so build/qubesdb/src/client/{libqubesdb.so,qubesdb-cmd} \
    build/qubesdb/src/daemon/qubesdb-daemon /run/programs
export PATH=/run/programs:/usr/sbin:/usr/bin:/sbin:/bin LD_LIBRARY_PATH=/run/programs
export PYTHONDONTWRITEBYTECODE=1 # or root would own files in the repository

# Ctrl-C reaches this script too. Only the closed input may stop the qube, and only once,
# because the runner kills the VM at a second signal.
trap '' INT HUP
exec 3<&0
setsid runner/run.py --console "$2" "$1" < /dev/null 3<&- &
runner=$!
{ cat <&3 > /dev/null; kill "$runner"; } 2> /dev/null &
wait "$runner"
