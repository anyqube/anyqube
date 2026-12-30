#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: new-private.sh FILE SIZE
# Makes a new, empty private disk, for example of SIZE 2G. The VM itself never formats one.
# Refuses a FILE that exists, whatever it is, so it cannot harm a disk or a device.
set -euo pipefail
[ $# = 2 ] || { echo "usage: $0 FILE SIZE" >&2; exit 2; }
PATH=$PATH:/usr/sbin:/sbin

new=$(mktemp "$1.XXXXXX")
trap 'rm -f "$new"' EXIT
truncate --size "$2" "$new"
mkfs.ext4 -q -m 0 -L anyqube-private "$new"
ln --no-target-directory "$new" "$1" # unlike mv, this never replaces a file
