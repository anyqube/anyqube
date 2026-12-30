#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Measures how fast a tiny VM reads and writes memory that it shares with the host.
# "make test-memory" builds what it needs and starts it.
set -euo pipefail
cd "$(dirname "$0")/../.."

[ -e /dev/kvm ] || exec python3 tests/memory/measure.py - - # it says so and stops
kver=${GUEST_KVER:-$(uname -r)}
kernel=${GUEST_KERNEL:-/boot/vmlinuz-$kver}
# Ubuntu lets only root read the kernel, and often only root use KVM.
as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)
if [ -r "$kernel" ]; then cat "$kernel"; else "${as_root[@]}" cat "$kernel"; fi > build/memory-vmlinuz
[ ! -w /dev/kvm ] || as_root=()

# The drivers that make /dev/dax0.0. Linux unpacks two archives one after the other.
rm -rf build/memory-modules
tests/vsock/modules.sh "$kver" build/memory-modules/modules nfit nd_pmem device_dax dax_pmem
(cd build/memory-modules && find . | cpio -o -H newc --quiet) |
    cat build/memory.cpio - > build/memory-initramfs.cpio

# Only this script holds the pipe open, so the VM ends with it, even when it is killed. On Ctrl-C
# it waits for the last message, which "tee" must still pass on.
trap '' INT
exec {alive}> >("${as_root[@]}" python3 tests/memory/measure.py build/memory-vmlinuz \
    build/memory-initramfs.cpio --until-input-closes 2>&1 | tee -i build/memory-speed.log)
wait $!
