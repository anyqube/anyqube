#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: enter.sh CHECKOUT NAME SETTINGS COMMAND PROGRAM [ARGUMENT...]
# bin/anyqube starts this as root, in a mount namespace of its own. It shows CHECKOUT read-only in
# a place that everyone can enter, and runs a program of runner/ from there: the daemons of a qube
# have users of their own, which may not look into a home folder. SETTINGS becomes a file named
# NAME. COMMAND is what the user calls bin/anyqube, for the hints. All of this is gone when the program ends; only an empty folder in /run stays.
set -euo pipefail
umask 022
case $2 in # bin/anyqube has checked it too. Here it becomes a path that root writes
    '' | .* | */*) echo "enter.sh: bad qube name $2" >&2; exit 1 ;;
esac
case $4 in # it is shown in a terminal
    anyqube | ./bin/anyqube) ;;
    *) echo "enter.sh: bad command name" >&2; exit 1 ;;
esac

files=/run/anyqube-files
mkdir -p "$files"
mount -t tmpfs -o mode=755,nosuid,nodev tmpfs "$files"
mkdir "$files/checkout"
mkdir -m 700 "$files/settings"
mount --bind -o ro,nosuid,nodev "$1" "$files/checkout"
printf '%s\n' "$3" > "$files/settings/$2"

programs=$files/checkout/build/programs
program=$files/checkout/runner/$5 command=$4
shift 5
# sudo has removed both. Not earlier: mount needs neither.
exec env ANYQUBE_COMMAND="$command" PATH="$programs:$PATH" LD_LIBRARY_PATH="$programs" "$program" "$@"
