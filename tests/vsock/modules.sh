#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: modules.sh KERNEL-VERSION DIRECTORY MODULE...
# Copies the drivers that a tiny VM needs, and what they need, unpacked into DIRECTORY. Its file
# "order" says in which order init.c must load them. Built-in ones are skipped.
set -euo pipefail
PATH=$PATH:/usr/sbin:/sbin
kver=$1 to=$2
shift 2

mkdir -p "$to"
: > "$to/order"
for mod; do
    modprobe -S "$kver" --show-depends "$mod" | while read -r kind path _; do
        [ "$kind" = insmod ] || continue
        name=$(basename "$path"); name=${name%.zst}; name=${name%.xz}; name=${name%.gz}
        ! grep -qxF "$name" "$to/order" || continue
        case $path in
            *.zst) zstd -dqc "$path" ;;
            *.xz) xz -dc "$path" ;;
            *.gz) gzip -dc "$path" ;;
            *) cat "$path" ;;
        esac > "$to/$name"
        echo "$name" >> "$to/order"
    done
done
