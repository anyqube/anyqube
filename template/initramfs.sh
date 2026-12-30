#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: initramfs.sh OUTPUT [EXTRA_FILES]
# Packs build/template_init, template/files, and build/libvchan.so in place of the Xen library.
# EXTRA_FILES is a directory that is put on top.
set -euo pipefail
out=$(realpath "$1") extra=${2:+$(realpath "$2")}
cd "$(dirname "$0")/.."
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
chmod 755 "$new"
mkdir "$new"/{dev,sys,root,files}
cp build/template_init "$new/init"
cp -r template/files/. "$new/files"
install -D build/libvchan.so "$new/files/usr/lib64/libvchan-xen.so.1"
[ -z "$extra" ] || cp -r "$extra/." "$new/files"
(cd "$new" && find . | cpio --create --format newc --quiet) > "$out"
