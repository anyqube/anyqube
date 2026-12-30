#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Checks that passt runs under our limits on Ubuntu 24.04. Needs passt, nft, ip and sudo.
# Everything happens in a private network with a firewall of its own; see check.py.
# Exit status: 0 proven, 1 failed, 2 not proven because Ubuntu's limit is off.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
user=54054 # a user number without a name
limit=/proc/sys/kernel/apparmor_restrict_unprivileged_userns

fail() { echo "FAIL: $1" >&2; exit 1; }

for tool in passt nft ip setpriv unshare; do
    sudo sh -c "command -v $tool" >/dev/null || fail "$tool is not installed"
done
if getent passwd "$user" >/dev/null; then fail "user number $user has a name"; fi
if pgrep -u "$user" >/dev/null; then fail "user number $user is in use"; fi

# shellcheck disable=SC1091
echo "Ubuntu:  $(. /etc/os-release && echo "$PRETTY_NAME")"
echo "Kernel:  $(uname -r)"
echo "passt:   $(dpkg-query -W -f '${Version}' passt)"
echo "nft:     $(sudo nft --version), package $(dpkg-query -W -f '${Version}' nftables)"

# The setting alone is not enough: the limit must also stop our user number.
# This only reads the setting. Never change it here.
proven=yes
if [ "$(cat "$limit" 2>/dev/null)" = 1 ]; then
    echo "Limit on user namespaces: on"
else
    echo "Limit on user namespaces: OFF"
    proven=no
fi
if sudo setpriv --reuid "$user" --regid "$user" --clear-groups \
    unshare --user --map-root-user --net true 2>/dev/null; then
    echo "An ordinary program gains rights in a user namespace: YES"
    proven=no
else
    echo "An ordinary program gains rights in a user namespace: no"
fi

# With the limit on, only root can make a private network. passt itself never runs as root.
firewall() { sudo nft --stateless list ruleset; }
before=$(firewall)
status=0
sudo timeout 60 unshare --net --mount --pid --fork --kill-child --mount-proc \
    python3 -I "$here/check.py" "$(stat -L -c %i /proc/self/ns/net)" "$user" || status=$?

after=$(firewall)
[ "$before" = "$after" ] || fail "the firewall of this computer changed"
echo "ok: the firewall of this computer is unchanged"
if pgrep -l -u "$user"; then fail "a process of user $user is left"; fi
echo "ok: no process of user $user is left"

[ "$status" = 0 ] || fail "check.py ended with status $status"
if [ "$proven" = no ]; then
    echo "not proven: Ubuntu's limit on user namespaces is off"
    exit 2
fi
echo "NOT TESTED: UDP packets from outside do reach the qube side with this passt, see issue #54"
echo "PASS, except for UDP: passt runs under our limits, with Ubuntu's limit on"
