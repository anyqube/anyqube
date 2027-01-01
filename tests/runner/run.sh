#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: run.sh [anyqube|disks|fedora|full|guid|hangs|messages|network|qrexec|terminal|windows|xorg|xterm]
# Builds a tiny VM with QubesDB in it and runs check.py, which starts it with the runner.
# With an argument it runs check_disks.py instead; "disks", "full" and "guid" need the tiny VM too.
# The runner then also starts qrexec-daemon, so these refuse to run on a Qubes computer.
# "make test-vm" calls this after tests/vsock/run.sh, which leaves the kernel and drivers.
# The daemons get private /run and /var/log. See tests/qubesdb/guard.sh.
# Tests in two checkouts can run at the same time: a private network hides their sockets from
# each other. The runner never sees the desktop of this computer. guard.sh must look before that, or it would not see those of this computer.
# The inner one belongs to the root of the test, which may set firewall rules only there.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Only one test in a checkout: a second one would delete files that the first still uses.
# The lock is on the directory, so it leaves no file. It ends with the last process that has it.
# sudo does not pass it on, but tee has it too, and lives as long as the test can still write.
exec {checkout}< .
flock -n "$checkout" || { echo "refusing to start: a test already runs in this checkout" >&2; exit 1; }

own_sockets() { stat -c '%i %F %Y %n' /var/run/qubes/qubesdb* 2>/dev/null || true; }

mode=${1:-}
[ -z "$mode" ] || tests/runner/guard.sh
tests="check.py"; [ -z "$mode" ] || tests="check_disks.py $mode"
root=build/runner-initramfs
qdb=build/qubesdb/src
qrexec=build/qrexec/src
export LD_LIBRARY_PATH=$PWD/build:$PWD/$qdb/client
# Fedora runs with what "make" built, the tiny VM with what the test built.
path=/mnt/build/programs libraries=/mnt/build/programs
if [ "$mode" = xterm ]; then path+=:/mnt/build/windows libraries+=:/mnt/build/windows; fi

if [[ " disks full guid " = *" $mode "* ]] || [ -z "$mode" ]; then
    path=/mnt/$qdb/daemon:/mnt/$qdb/client:/mnt/$qrexec/daemon:/mnt/build/windows
    libraries=/mnt/build:/mnt/$qdb/client:/mnt/$qrexec/libqrexec:/mnt/build/windows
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
# The users of the VMs, of the daemons, of passt and of qubes-guid and the group kvm must exist in the namespace, not only root.
vms="$((0x70000000)) $((0x70000000)) 327680"
kvm=$(getent group kvm | cut -d: -f3)
users=() # "anyqube" is used by a person, with the real sudo. Only that test may touch files of theirs
if [ "$mode" = anyqube ]; then
    [ "$(id -u)" != 0 ] || { echo "run this test without sudo" >&2; exit 1; }
    tty=$(getent group tty | cut -d: -f3) # sudo gives its new terminal to this group
    users=("$(id -u) $(id -u) 1" "$(id -g) $(id -g) 1"$'\n'"$tty $tty 1")
fi
before=$(own_sockets)
status=0
# The test gets its own /var/tmp, so that it finds every file left there, and only its own.
rm -rf build/var-tmp
mkdir -p build/var-tmp
# The logs of a test that fails, for CI.
mkdir -p build/runner-logs
rm -f "build/runner-logs/$mode-"*
chmod 1777 build/var-tmp build/runner-logs # like the real one: the root of the test is not its owner
# /mnt: root in the inner namespace may not look into a private home directory.
# shellcheck disable=SC2016
"${as_root[@]}" timeout 300 unshare --mount --net bash -euc '
    mount --bind "$1" /mnt
    cd /mnt
    # The kernel accepts only one write. The printf of Ubuntu 26.04 makes one for each line.
    # guard.sh wants the line with only root first.
    lines() { python3 -Ic "import os, sys; os.write(1, \"\n\".join(sys.argv[1:]).encode())" "$@"; }
    map() { # FILE LINES...; fails until the new namespace exists
        for _ in {1..500}; do
            if error=$({ lines "${@:2}" > "/proc/$$/$1"; } 2>&1); then return; fi
            sleep 0.01
        done
        echo "FAIL: cannot write $1: $error" >&2
        kill $$
        exit 1
    }
    (map gid_map "0 0 1" "$5 $5 1" "$4" ${9:+"$9"}; map uid_map "0 0 1" "$4" ${8:+"$8"}) &
    exec unshare --user \
        bash -c "until grep -q . /proc/self/uid_map; do sleep 0.01; done; exec \"\$@\"" - \
        unshare --mount --net --pid --fork --kill-child --mount-proc \
        env -u DISPLAY -u XAUTHORITY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS \
            PATH="$2:$3" LD_LIBRARY_PATH="$7" bash -euc "
        for dir in /run /var/log; do
            mount -t tmpfs tmpfs \$dir
            mkdir \$dir/qubes
            mount -t tmpfs tmpfs \$dir/qubes
        done
        mount --bind /mnt/build/var-tmp /var/tmp
        tests/qubesdb/guard.sh
        exec python3 -u tests/runner/$6"' - "$PWD" "$path" "$PATH" "$vms" "$kvm" "$tests" "$libraries" "${users[@]}" 2>&1 |
    tee "build/runner${mode:+-$mode}.log" || status=$?
after=$(own_sockets)
printf 'QubesDB sockets of this computer before:\n%s\nand after:\n%s\n' \
    "${before:-none}" "${after:-none}"
[ "$before" = "$after" ] || { echo "FAIL: they changed" >&2; exit 1; }
exit "$status"
