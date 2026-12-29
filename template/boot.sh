#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: boot.sh [EXTRA_FILES [KERNEL_OPTIONS]]
# Boots the template read-only with a new temporary layer. The console is on stdout.
# EXTRA_FILES is a directory that is copied into the layer, on top of template/files.
set -euo pipefail
cd "$(dirname "$0")/.."

image=build/template
run=$(mktemp -d build/run.XXXXXX)
trap 'rm -rf "$run"' EXIT

mkdir -p "$run"/initramfs/{dev,sys,root,files}
cp build/template_init "$run/initramfs/init"
cp -r template/files/. "$run/initramfs/files"
[ -z "${1:-}" ] || cp -r "$1/." "$run/initramfs/files"
(cd "$run/initramfs" && find . | cpio --create --format newc --quiet) > "$run/initramfs.cpio"

truncate --size 10G "$run/layer.img"
truncate --size 1G "$run/swap.img"
PATH=$PATH:/usr/sbin:/sbin mkswap "$run/swap.img" > /dev/null 2>&1

options=(
    # The template asks for an SELinux relabel, which would replace the normal boot.
    systemd.unit=multi-user.target
    # It would grow the root file system on a Xen disk that does not exist here.
    systemd.mask=qubes-rootfs-resize.service
)
accel=tcg,thread=multi
[ ! -w /dev/kvm ] || accel=kvm
disk() { # NAME FILE OPTIONS
    echo "-drive if=none,id=$1,format=raw,file=$2,$3 -device virtio-blk-pci,drive=$1,serial=anyqube-$1"
}
# shellcheck disable=SC2046 # the words are meant to be split
timeout "${BOOT_TIMEOUT:-600}" qemu-system-x86_64 \
    -machine q35 -accel "$accel" -cpu max -m 2048 -smp 2 -sandbox on \
    -nodefaults -no-reboot -display none -serial stdio -nic none \
    $(disk root "$image/root.img" readonly=on) \
    $(disk layer "$run/layer.img" cache=unsafe,discard=unmap) \
    $(disk swap "$run/swap.img" cache=unsafe) \
    -object rng-random,id=rng,filename=/dev/urandom -device virtio-rng-pci,rng=rng \
    -kernel "$image/vmlinuz" -initrd "$run/initramfs.cpio" \
    -append "console=ttyS0 panic=-1 ${options[*]} ${2:-}" < /dev/null
