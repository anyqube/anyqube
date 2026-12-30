#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: boot.sh PRIVATE [EXTRA_FILES [KERNEL_OPTIONS [QEMU_OPTIONS...]]]
# A tool for the tests; runner/run.py starts a qube. It takes no lock on the disks, and has no
# QubesDB, so it switches off the check that the VM got its settings.
# Boots the template read-only with a new temporary layer. The console is on stdout.
# If the VM refuses to start, this ends with an error and the reason is on stderr. A
# finished repair of the private disk is also reported there, but not one that was cut off
# because the VM was killed. A VM that crashes or resets is an error too.
# PRIVATE is the private disk, a file made by new-private.sh. Changes to it are kept.
# With PRIVATE "none" the VM has no private disk; it must then refuse to start.
# EXTRA_FILES is a directory that is copied into the layer, on top of template/files.
# DISK_ORDER is the order in which the disks are attached. It must not matter.
# MODULES is another modules disk, or none. It comes last if DISK_ORDER does not name it.
set -euo pipefail
cd "$(dirname "$0")/.."

private=${1:?is missing: the private disk, or none}
[ "$private" = none ] || [ -f "$private" ] || # never a device of this computer
    { echo "$private is not a regular file" >&2; exit 1; }
image=build/template
modules=${MODULES:-$image/modules.img}
run=$(mktemp -d build/run.XXXXXX)
trap 'rm -rf "$run"' EXIT

template/initramfs.sh "$run/initramfs.cpio" "${2:-}"

truncate --size 10G "$run/layer.img"
truncate --size 1G "$run/swap.img"
PATH=$PATH:/usr/sbin:/sbin mkswap "$run/swap.img" > /dev/null 2>&1

mapfile -t options < <(grep -v '^#' template/kernel-options)
if [ -w /dev/kvm ]; then
    accel=kvm
else
    accel=tcg,thread=multi
    # Slow emulation can need more than the usual 45 seconds to find the disks.
    options+=(systemd.default_device_timeout_sec=150)
fi
declare -A disks=(
    [root]="$image/root.img,readonly=on"
    [layer]="$run/layer.img,cache=unsafe,discard=unmap"
    [swap]="$run/swap.img,cache=unsafe"
    [private]="${private//,/,,},discard=unmap"
    [modules]="${modules//,/,,},readonly=on"
)
drives=() last=()
attach() { # LIST NAME
    local -n list=$1
    local name=$2
    list+=(-drive "if=none,id=$name,format=raw,file=${disks[$name]}"
        -device "virtio-blk-pci,drive=$name,serial=anyqube-$name")
}
order=${DISK_ORDER:-root layer swap private}
for name in $order; do
    [ "$name $private" = "private none" ] || attach drives "$name"
done
[[ $modules = none || " $order " = *" modules "* ]] || attach last modules
# QEMU returns 0 after a reset as well. Only its SHUTDOWN event tells how the VM ended.
mkfifo "$run/qmp"
exec 3<> "$run/qmp" # stays open, because QEMU sends no events after the end of its input
echo '{"execute": "qmp_capabilities"}' >&3
shopt -s lastpipe # the loop can then set a variable
failed=
timeout "${BOOT_TIMEOUT:-600}" qemu-system-x86_64 \
    -machine q35 -accel "$accel" -cpu max -m 2048 -smp 2 -sandbox on \
    -nodefaults -no-reboot -display none -serial stdio -nic none \
    -chardev "file,id=qmp,path=$run/events,input-path=$run/qmp" -mon chardev=qmp,mode=control \
    "${drives[@]}" \
    -object rng-random,id=rng,filename=/dev/urandom -device virtio-rng-pci,rng=rng \
    -kernel "$image/vmlinuz" -initrd "$run/initramfs.cpio" \
    -append "console=ttyS0 panic=-1 anyqube.no-settings ${options[*]} ${3:-}" "${@:4}" "${last[@]}" < /dev/null |
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line"
        # The console is hostile input: show no control characters from it on stderr.
        text=${line//[^[:print:]]/}
        case $text in
            "ANYQUBE-INIT NOTE "*) echo "${text#ANYQUBE-INIT NOTE }" >&2 ;;
            "ANYQUBE-INIT FAIL "*)
                failed=yes
                echo "The VM did not start: ${text#ANYQUBE-INIT FAIL }" >&2 ;;
        esac
    done
[ -z "$failed" ] || exit 1
grep -q '"event": "SHUTDOWN".*"reason": "guest-shutdown"' "$run/events" ||
    { echo "The VM crashed or restarted" >&2; exit 1; }
