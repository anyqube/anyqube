#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Measures how fast a tiny VM reads and writes memory that it shares with the host.
# "make test-memory" builds what it needs and starts it.
set -euo pipefail
cd "$(dirname "$0")/../.."

[ -e /dev/kvm ] || exec python3 tests/memory/measure.py - - # it says so and stops
kernel=${GUEST_KERNEL:-/boot/vmlinuz-$(uname -r)}
# Ubuntu lets only root read the kernel, and often only root use KVM.
as_root=(); [ "$(id -u)" = 0 ] || as_root=(sudo)
if [ -r "$kernel" ]; then cat "$kernel"; else "${as_root[@]}" cat "$kernel"; fi > build/memory-vmlinuz
[ ! -w /dev/kvm ] || as_root=()
"${as_root[@]}" python3 tests/memory/measure.py build/memory-vmlinuz build/memory.cpio 2>&1 |
    tee build/memory-speed.log
