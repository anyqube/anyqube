#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: private.sh VAR_TMP OWNER tests/manual/run-private.sh SETTINGS LOG
# The scripts in this folder start a qube with this. tests/runner/private.sh runs it as root in
# a private space, where the computer's own /run, /var/log and /var/tmp are out of reach. It
# stops the qube when its input closes. When it ends, the kernel ends all it started.
set -euo pipefail
cd "$(dirname "$0")/../.."
tests/manual/refuse-on-qubes.sh
[ $$ = 1 ] || { echo "$0 must be started by private.sh, see its first lines" >&2; exit 2; }
export PYTHONDONTWRITEBYTECODE=1 # or root would own files in the repository

echo "ANYQUBE-MANUAL start" >> "$2" # the time for the password is over

# Ctrl-C reaches this script too. Only the closed input may stop the qube, and only once,
# because the runner kills the VM at a second signal.
trap '' INT HUP
exec 3<&0
setsid runner/run.py --console "$2" "$1" < /dev/null 3<&- &
runner=$!
{ cat <&3 > /dev/null; kill "$runner"; } 2> /dev/null &
wait "$runner"
