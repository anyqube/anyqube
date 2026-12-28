#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Boots a tiny VM on KVM and checks that it can greet the host over vsock.
set -euo pipefail
cd "$(dirname "$0")/../.."

cid=${ANYQUBE_CID:-4242}
kver=${GUEST_KVER:-$(uname -r)}
kernel=${GUEST_KERNEL:-/boot/vmlinuz-$kver}
root=build/initramfs
as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)

for dev in /dev/kvm /dev/vhost-vsock; do
    [ -e "$dev" ] || { echo "missing $dev" >&2; exit 2; }
done

rm -rf "$root"
mkdir -p "$root/modules"
cp build/init "$root/init"
"${as_root[@]}" cat "$kernel" > build/vmlinuz

# Copy the drivers the guest needs, in load order. Built-in ones are skipped.
: > "$root/modules/order"
for mod in virtio_pci vmw_vsock_virtio_transport; do
    /sbin/modprobe -S "$kver" --show-depends "$mod" | while read -r kind path _; do
        [ "$kind" = insmod ] || continue
        name=$(basename "$path"); name=${name%.zst}; name=${name%.xz}; name=${name%.gz}
        ! grep -qxF "$name" "$root/modules/order" || continue
        case $path in
            *.zst) zstd -dqc "$path" ;;
            *.xz) xz -dc "$path" ;;
            *.gz) gzip -dc "$path" ;;
            *) cat "$path" ;;
        esac > "$root/modules/$name"
        echo "$name" >> "$root/modules/order"
    done
done
(cd "$root" && find . | cpio -o -H newc --quiet) > build/initramfs.cpio

python3 tests/vsock/host.py "$cid" > build/host.log 2>&1 &
host=$!
trap 'kill "$host" 2>/dev/null || true' EXIT
for _ in $(seq 50); do grep -q listening build/host.log && break; sleep 0.1; done
grep -q listening build/host.log || { cat build/host.log >&2; exit 1; }

"${as_root[@]}" timeout 60 qemu-system-x86_64 \
    -machine q35,accel=kvm -cpu host -m 512 -smp 1 \
    -nodefaults -no-reboot -display none -serial stdio -nic none \
    -device "vhost-vsock-pci,guest-cid=$cid" \
    -kernel build/vmlinuz -initrd build/initramfs.cpio \
    -append "console=ttyS0 panic=-1 quiet" < /dev/null 2>&1 | tee build/guest.log

if grep -q "ANYQUBE-GUEST PASS" build/guest.log && wait "$host"; then
    echo "PASS: the VM and the host exchanged messages over vsock"
else
    cat build/host.log >&2
    echo "FAIL" >&2
    exit 1
fi
