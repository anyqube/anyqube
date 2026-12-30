#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: run.sh [disks|fedora]
# Builds a tiny VM with QubesDB in it and runs check.py, which starts it with the runner.
# With an argument it runs check_disks.py instead; "fedora" needs no tiny VM.
# "make test-vm" calls this after tests/vsock/run.sh, which leaves the kernel and drivers.
# The daemons get private /run and /var/log. See private.sh and tests/qubesdb/guard.sh.
set -euo pipefail
cd "$(dirname "$0")/../.."

own_sockets() { stat -c '%i %F %Y %n' /var/run/qubes/qubesdb* 2>/dev/null || true; }

mode=${1:-}
tests="check.py"; [ -z "$mode" ] || tests="check_disks.py $mode"
root=build/runner-initramfs
qdb=build/qubesdb/src
export LD_LIBRARY_PATH=$PWD/build:$PWD/$qdb/client

if [ "$mode" != fedora ]; then
    rm -rf "$root"
    mkdir -p "$root"/{bin,dev,lib64,run/qubes,var/log/qubes}
    ln -s lib64 "$root/lib"
    ln -s ../run "$root/var/run"
    cp -r build/initramfs/modules "$root/modules"
    cp build/init build/runner_test "$root/"
    cp "$qdb/daemon/qubesdb-daemon" "$root/bin/"
    ldd "$root/runner_test" "$root/bin/qubesdb-daemon" | grep -o '/[^ ]*\.so[^ ]*' | sort -u |
        xargs cp -Lt "$root/lib64"
    (cd "$root" && find . | cpio -o -H newc --quiet) > build/runner-initramfs.cpio
fi

as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)
before=$(own_sockets)
status=0
# shellcheck disable=SC2086 # $tests can be two words
"${as_root[@]}" timeout 300 env PATH="$PATH" \
    tests/runner/private.sh "" "" python3 -u tests/runner/$tests 2>&1 |
    tee "build/runner${mode:+-$mode}.log" || status=$?
after=$(own_sockets)
printf 'QubesDB sockets of this computer before:\n%s\nand after:\n%s\n' \
    "${before:-none}" "${after:-none}"
[ "$before" = "$after" ] || { echo "FAIL: they changed" >&2; exit 1; }
exit "$status"
