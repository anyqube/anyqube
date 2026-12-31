#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: initramfs.sh OUTPUT [EXTRA_FILES]
# Packs build/template_init, the network programs from fetch.sh, template/files, and build/libvchan.so and
# build/libxengnttab.so in place of the Xen libraries.
# EXTRA_FILES is a directory that is put on top.
set -euo pipefail
out=$(realpath "$1") extra=${2:+$(realpath "$2")}
cd "$(dirname "$0")/.."
new=$(mktemp -d)
trap 'rm -rf "$new"' EXIT
chmod 755 "$new"
mkdir "$new"/{dev,sys,root,files}
cp build/template_init "$new/init"
grep '  network/' template/unpacked.sha256 > "$new/list"
(cd build/template && sha256sum --check --quiet --strict "$new/list" &&
    sed 's|.*  network/||' "$new/list" | (cd network && xargs cp --parents -t "$new/files"))
rm "$new/list"
cp -r template/files/. "$new/files"
chmod 440 "$new"/files/etc/sudoers.d/* # git does not keep this, and visudo wants it
install -D build/libvchan.so "$new/files/usr/lib64/libvchan-xen.so.1"
install -D build/libxengnttab.so "$new/files/usr/lib64/libxengnttab.so.1"
[ -z "$extra" ] || cp -r "$extra/." "$new/files"
(cd "$new" && find . | cpio --create --format newc --quiet) > "$out"
