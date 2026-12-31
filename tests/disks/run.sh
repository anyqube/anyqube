#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Checks that template/init.c refuses missing, unknown and damaged disks, says why, and changes
# none. That needs nothing of Fedora, so this uses a tiny VM: the kernel of this computer, the
# real build/template_init, and disks made here. With good disks it must get past every check.
# The initramfs lacks the files for Fedora, because init reads them only after the checks.
# tests/template/run.sh does two of these with the template's kernel and complete initramfs.
set -euo pipefail
cd "$(dirname "$0")/../.."
PATH=$PATH:/usr/sbin:/sbin

[ -e /dev/kvm ] || { echo "missing /dev/kvm" >&2; exit 2; }
kver=${GUEST_KVER:-$(uname -r)}
kernel=${GUEST_KERNEL:-/boot/vmlinuz-$kver}
as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
rm -f build/disks-*.log
"${as_root[@]}" cat "$kernel" > "$tmp/vmlinuz"
[ ! -w /dev/kvm ] || as_root=()

# Only this test may leave the network programs out: initramfs.sh itself must insist on them.
mkdir -p "$tmp/top/build"
cp -r template "$tmp/top/"
cp build/template_init build/libvchan.so "$tmp/top/build/"
if "$tmp/top/template/initramfs.sh" "$tmp/top/out" > "$tmp/log" 2>&1 || [ -e "$tmp/top/out" ]; then
    echo "FAIL: initramfs.sh works without the network programs" >&2; exit 1
fi
grep -q 'build/template' "$tmp/log" || { cat "$tmp/log" >&2; exit 1; }
echo "refused: initramfs.sh without the network programs"

# Linux unpacks two archives one after the other. The first one holds what the real one does.
mkdir -p "$tmp"/real/{dev,sys,root,files} "$tmp/test"
cp build/template_init "$tmp/real/init"
cp -r template/files/. "$tmp/real/files"
cp build/disks_load "$tmp/test/load"
tests/vsock/modules.sh "$kver" "$tmp/test/drivers" virtio_pci virtio_blk dm_snapshot ext4
for dir in real test; do (cd "$tmp/$dir" && find . | cpio -o -H newc --quiet); done > "$tmp/initrd"

disks=$tmp/disks
mkdir "$disks"
for name in private other; do template/new-private.sh "$disks/$name.img" 64M; done
truncate --size 64M "$disks"/{root,layer,swap,empty}.img
printf 'label: gpt\nsize=1M\nsize=1M\nsize=40M\n' | sfdisk -q "$disks/root.img" # no file system
mkswap "$disks/swap.img" > /dev/null 2>&1
put() { printf data | dd of="$disks/$1.img" bs=1 seek="$2" conv=notrunc status=none; } # NAME BYTE
cp "$disks/layer.img" "$disks/used-layer.img" && put used-layer $((64 * 1024 * 1024 - 5))
cp "$disks/swap.img" "$disks/used-swap.img" && put used-swap 40000000
cp "$disks/swap.img" "$disks/mixed-swap.img" && put mixed-swap 1080 # the ext4 signature is here
yes "not a file system" | head -c 64M > "$disks/garbage.img" || true
cp "$disks/private.img" "$disks/short.img" && truncate --size 32M "$disks/short.img"
cp "$disks/private.img" "$disks/bad-super.img" && put bad-super 1056
mkfs.ext4 -q "$disks/no-label.img" 64M
for entry in "modules $kver" "other-kernel 6.19.10-other"; do
    read -r name version <<< "$entry"
    mkdir -p "$tmp/tree-$name/lib/modules/$version"
    template/modules.sh "$disks/$name.img" test "$version" "$tmp/tree-$name" 2> "$tmp/log" ||
        { cat "$tmp/log" >&2; exit 1; }
done

failed=0
boot() { # NAME FILE:SERIAL...; init must stop. Its reason is then in $reason
    local log=build/disks-$1.log options=() disk more n=0
    shift
    for disk in root.img:anyqube-root "$@"; do
        n=$((n + 1)) more=
        [[ $disk != *:anyqube-modules ]] || more=,readonly=on
        options+=(-drive "if=none,id=test$n,format=raw,file=$disks/${disk%:*}$more"
            -device "virtio-blk-pci,drive=test$n,serial=${disk#*:}")
    done
    # loglevel: a message of the kernel could land in the middle of the line of init.
    "${as_root[@]}" timeout 60 qemu-system-x86_64 -machine q35,accel=kvm -cpu host -m 512 -smp 2 \
        -sandbox on -nodefaults -no-reboot -display none -serial stdio -nic none "${options[@]}" \
        -kernel "$tmp/vmlinuz" -initrd "$tmp/initrd" \
        -append "console=ttyS0 panic=-1 loglevel=1 rdinit=/load" < /dev/null > "$log" 2>&1 || true
    reason=$(tr -d '\r' < "$log" | sed -n 's/.*ANYQUBE-INIT FAIL //p')
}
refused() { # NAME REASON FILE:SERIAL...
    local bad=
    (cd "$disks" && sha256sum -- *.img) > "$tmp/before"
    boot "$1" "${@:3}"
    [ "$reason" = "$2. No disk was changed." ] || bad="gave the reason '$reason'"
    (cd "$disks" && sha256sum --check --quiet "$tmp/before") || bad="${bad:+$bad, and }changed a disk"
    if [ -z "$bad" ]; then
        echo "refused, no disk changed: $1: $2"
    else
        failed=$((failed + 1))
        tail -n 20 "build/disks-$1.log"
        echo "FAIL: $1: expected '$2', but init $bad" >&2
    fi
}
system=(layer.img:anyqube-layer swap.img:anyqube-swap)
good=private.img:anyqube-private
modules=modules.img:anyqube-modules
refused none "no disk has the serial 'anyqube-private'" "${system[@]}" $modules
refused serial "disk vdd has the unknown serial 'other'" "${system[@]}" private.img:other $modules
refused no-serial "disk vdd has the unknown serial ''" "${system[@]}" private.img: $modules
refused extra "disk vde has the unknown serial 'other'" "${system[@]}" $good other.img:other $modules
refused two "two disks have the serial 'anyqube-private'" "${system[@]}" $good \
    other.img:anyqube-private $modules
refused no-label "the private disk does not have the label 'anyqube-private'" "${system[@]}" \
    no-label.img:anyqube-private $modules
for name in empty garbage; do
    refused $name "the private disk is empty or has no ext4 file system" "${system[@]}" \
        $name.img:anyqube-private $modules
done
refused short "the private disk is smaller than its file system" "${system[@]}" \
    short.img:anyqube-private $modules
refused bad-super "the private disk is damaged: wrong checksum of the ext4 superblock" \
    "${system[@]}" bad-super.img:anyqube-private $modules
# The VM writes to these two, so a disk of another kind must not get their serials.
for name in other used-layer; do
    refused layer-$name "the layer disk already contains data" $name.img:anyqube-layer \
        "${system[1]}" $good $modules
done
refused swap-other "the swap disk has no swap header" "${system[0]}" other.img:anyqube-swap $good \
    $modules
for name in used-swap mixed-swap; do
    refused $name "the swap disk already contains data" "${system[0]}" $name.img:anyqube-swap $good \
        $modules
done
refused no-modules "no disk has the serial 'anyqube-modules'" "${system[@]}" $good
refused other-kernel "the modules disk has no modules for the kernel $kver" "${system[@]}" $good \
    other-kernel.img:anyqube-modules
refused bad-modules "the modules disk has no usable ext4 file system" "${system[@]}" $good \
    garbage.img:anyqube-modules

# Last, because it may write to the layer. The root disk is empty, so init stops at its next step.
boot good "${system[@]}" $good $modules
if [[ $reason = "mount the template: "* ]]; then
    echo "accepted: good disks pass every check"
else
    failed=$((failed + 1))
    tail -n 20 build/disks-good.log
    echo "FAIL: good disks did not pass: '$reason'" >&2
fi
[ "$failed" = 0 ] || { echo "FAIL: $failed of 19" >&2; exit 1; }
echo "PASS: 18 wrong sets of disks are refused, and a good one is not"
