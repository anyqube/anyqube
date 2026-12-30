#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Succeeds only where a QubesDB daemon cannot reach the computer's own QubesDB.
# On a Qubes computer the daemon would otherwise delete the real sockets.
# This script only looks; it is safe to run anywhere.
set -euo pipefail

refuse() { echo "refusing to start QubesDB: $1" >&2; exit 1; }

# The first user namespace maps every user. In ours the first line maps only root;
# tests/runner/run.sh adds more lines, which are not read here.
read -r _ _ users < /proc/self/uid_map
[ "$users" = 1 ] || refuse "not in a private user namespace"
for dir in /var/run/qubes /var/log/qubes; do
    mountpoint -q "$dir" || refuse "$dir is not a private mount"
    [ "$(stat -f -c %T "$dir")" = tmpfs ] || refuse "$dir is not a tmpfs"
    [ -z "$(ls -A "$dir")" ] || refuse "$dir is not empty"
done
