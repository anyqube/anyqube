#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Fails on a Qubes OS qube and in dom0. Our programs would replace the real sockets there.
# This script only looks; it is safe to run anywhere. One sign is enough.
set -euo pipefail
# The tests name a second place to look at. It can add a refusal, but never prevent one.
for root in "" "${ANYQUBE_TEST_ROOT:-}"; do
    for sign in /etc/qubes-release /etc/qubes /etc/qubes-rpc /usr/share/qubes /usr/lib/qubes \
        /run/qubes/qubesdb.sock /run/qubes/qubesd.sock; do
        if [ -e "$root$sign" ] || [ -L "$root$sign" ]; then
            echo "REFUSED: this is a Qubes OS computer ($root$sign exists)." >&2
            echo "Use an ordinary Ubuntu computer. Nothing was started or changed." >&2
            exit 1
        fi
    done
done
