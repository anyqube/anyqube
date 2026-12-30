#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: modules.sh FILE FROM [VERSION TREE...]
# Makes FILE, the read-only disk with the modules of the kernel VERSION, out of unpacked
# packages. Needs no root rights and mounts nothing. FROM is one word that names what the
# disk is made from. The same tools and input give the same file. FILE.sha256 holds its
# checksum and FROM. Without VERSION this only checks FILE, and fails if it does not match.
set -euo pipefail
umask 022
PATH=$PATH:/usr/sbin:/sbin
export LC_ALL=C TZ=UTC
file=$(realpath "$1")
from="# made by $(sha256sum < "$0" | cut -c1-64) from $2"

if [ $# = 2 ]; then
    cd "$(dirname "$file")"
    grep -qxF "$from" "$file.sha256" && sha256sum --check --quiet --strict "$file.sha256"
    exit
fi
version=$3
new=$(mktemp -d "$file.XXXXXX")
trap 'rm -rf "$new"' EXIT
mkdir "$new/all"
for tree in "${@:4}"; do cp -Prl "$tree/." "$new/all"; done
depmod --basedir "$new/all" "$version"
mkdir "$new/disk"
mv "$new/all/lib/modules/$version" "$new/disk/"
rm -f "$new/disk/$version"/{build,source} # links to the kernel's source, which is not here
# template/init.c copies this one to /etc.
[ ! -e "$new/all/etc" ] || mv "$new/all/etc" "$new/disk/$version/etc"

cd "$new/disk"
bad=$(find . ! -type f ! -type d -o -name '*[!A-Za-z0-9_.+,-]*')
[ -z "$bad" ] || { echo "unexpected in the packages: $bad" >&2; exit 1; }
id=6e1f0c7e-4100-4000-8000-000000000041
export E2FSPROGS_FAKE_TIME=1700000000 SOURCE_DATE_EPOCH=1700000000 # any fixed time
truncate --size 256M "$new/image"
mkfs.ext4 -q -b 4096 -m 0 -N 8192 -O ^has_journal,^resize_inode -L anyqube-modules -U "$id" \
    -E "hash_seed=$id,root_owner=0:0,lazy_itable_init=0" "$new/image"
{
    find . -mindepth 1 -type d -printf 'mkdir %P\n' | sort
    find . -type f -printf 'write %P %P\n' | sort
} | debugfs -w -f - "$new/image" > /dev/null 2>&1
# debugfs reports no failure, so compare the result. Its complaints are about file owners.
mkdir "$new/check"
debugfs -R "rdump /$version $new/check" "$new/image" > /dev/null 2>&1
diff -r "$new/disk" "$new/check"
e2fsck -f -n "$new/image" > "$new/log" 2>&1 || { cat "$new/log" >&2; exit 1; }

chmod 444 "$new/image"
printf '%s  %s\n%s\n' "$(sha256sum < "$new/image" | cut -c1-64)" "${file##*/}" "$from" \
    > "$new/sum"
mv "$new/image" "$file"
mv "$new/sum" "$file.sha256"
