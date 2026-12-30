#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: fetch.sh [OUTPUT [PACKAGES]]
# Downloads the pinned Qubes template and Fedora kernel, checks them, and unpacks
# root.img and vmlinuz into OUTPUT, build/template by default. Needs no root rights.
# With the directory PACKAGES, the packages stay there, and one that is already there is
# checked again but not downloaded again. Otherwise no package is left behind.
# The files are untrusted data: nothing from them runs on this computer.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."

template_url=https://yum.qubes-os.org/r4.3/templates-itl/rpm/qubes-template-fedora-44-minimal-4.3.0-202607140136.noarch.rpm
template_sum=b2b7451ec90f18b6a5da373283a6dba8eea8975378f0a306572248ffcfa20320
kver=6.19.10-300.fc44.x86_64
kernel_url=https://dl.fedoraproject.org/pub/fedora/linux/releases/44/Everything/x86_64/os/Packages/k/kernel-core-$kver.rpm
kernel_sum=a69aebcfe61ed91a593926dd008a5178e0a84dff04b3700cf25b4d92032c4b6d

out=${1:-build/template}
sums=$PWD/template/unpacked.sha256 # of the files below, as they are in the pinned packages
unpacked_ok() { (cd "$1" && sha256sum --check --quiet --strict "$sums"); }
if [ -e "$out" ]; then
    unpacked_ok "$out" || { echo "$out is old or damaged; delete it to fetch again" >&2; exit 1; }
    echo "$out is up to date"
    exit 0
fi
mkdir -p "$(dirname "$out")"
new=$(mktemp -d "$out.XXXXXX")
trap 'rm -rf "$new"' EXIT
packages=${2:-$new}

get() { # NAME URL SHA256 KEYFILE; downloads if needed, and always checks
    if [ ! -e "$packages/$1.rpm" ]; then
        echo "downloading $2"
        curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
            --retry 3 --output "$packages/$1.rpm" "$2"
    fi
    template/verify.sh "$packages/$1.rpm" "$3" "$4"
}
unpack() { # NAME PATTERN
    mkdir "$new/$1"
    rpm2cpio "$packages/$1.rpm" |
        (cd "$new/$1" && cpio --extract --quiet --make-directories --no-absolute-filenames "$2")
    [ "$packages" != "$new" ] || rm "$new/$1.rpm"
}

# Check every package before unpacking any.
get kernel "$kernel_url" "$kernel_sum" template/keys/fedora-44.asc
get template "$template_url" "$template_sum" template/keys/qubes-4.3.asc

unpack kernel "./lib/modules/$kver/vmlinuz"
mv "$new/kernel/lib/modules/$kver/vmlinuz" "$new/vmlinuz"

unpack template '*/root.img.part.*'
# The image is 20 GB with about 2.5 GB of data. --sparse keeps the holes.
cat "$new"/template/var/lib/qubes/vm-templates/fedora-44-minimal/root.img.part.* |
    tar --extract --sparse --no-same-owner --strip-components=4 --directory "$new" \
        builder/build/qubeized_images/fedora-44-minimal/root.img
chmod 444 "$new/root.img"
unpacked_ok "$new"

rm -r "$new/kernel" "$new/template"
chmod 755 "$new"
mv "$new" "$out"
trap - EXIT
du -h "$out"/*
