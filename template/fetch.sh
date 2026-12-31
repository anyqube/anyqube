#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: fetch.sh [OUTPUT [PACKAGES]]
# Downloads the pinned Qubes template and Fedora kernel, checks them, and unpacks
# root.img and vmlinuz into OUTPUT, build/template by default. Needs no root rights.
# Also makes modules.img there, the disk with all modules of that kernel, and the
# directory network with the network programs of Qubes OS, which the template lacks.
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
modules_url=${kernel_url%/*}
modules=(modules-core modules modules-extra)
modules_sums=(97c409946fa6eeaf5d026bdb214a709d40a7a9204a3efb38ff23a59f518239d3
    94045c641cc0edda2987dbe5a3468265c38383589a280e2adc106a3c05bee039
    62047ba3ab7e928209c212cecbf23ffe170e709f3f7fdca5f489ecc9367b059a)
# Package, checksum and URL. The first one must have the version of the template's qubes-core-agent.
# What they name too but do not need here, such as a proxy, is left out: see docs/design.md.
fedora=${kernel_url%/k/*}
network=(
    "qubes-core-agent-networking 01fad4253f39f31637e2e2baa91220177f78070b5bb03081c10889fc01283c2b
        https://yum.qubes-os.org/r4.3/current/vm/fc44/rpm/qubes-core-agent-networking-4.3.46-1.fc44.noarch.rpm"
    "iproute 756b149f3d89a8a1dfb1d91abbb85fc2c9f0775283e4db6848aec356b1c73517
        $fedora/i/iproute-6.17.0-2.fc44.x86_64.rpm"
    "nftables c90f4fec4e9056df3cb086658bb6a140ba06e5e10eb575b3db3928b8050922a7
        $fedora/n/nftables-1.1.6-2.fc44.x86_64.rpm"
    "libmnl 58147320637f46f579e9daca75b454f16856bc3ef9107843a6f5d043c634020f
        $fedora/l/libmnl-1.0.5-9.fc44.x86_64.rpm"
    "libnftnl 0e32e03ca1d7d157e3eba5c8e1e2bf7f978ebf38aeda2ad86829337c841b76ed
        $fedora/l/libnftnl-1.3.1-2.fc44.x86_64.rpm"
    "iptables-libs b0a1fe5daf139d5ebe3e27a4f6423f794bcd72545830fc4d6f17112a45efe79f
        $fedora/i/iptables-libs-1.8.11-13.fc44.x86_64.rpm"
)
from=$(echo "$kernel_sum ${modules_sums[*]}" | sha256sum | cut -c1-64)

out=${1:-build/template}
sums=$PWD/template/unpacked.sha256 # of the files below, as they are in the pinned packages
unpacked_ok() { (cd "$1" && sha256sum --check --quiet --strict "$sums"); }
modules_ok() { template/modules.sh "$1/modules.img" "$from"; }
if [ -e "$out" ]; then
    { modules_ok "$out" && unpacked_ok "$out"; } || { echo "$out is old or damaged; delete it to fetch again" >&2; exit 1; }
    echo "$out is up to date"
    exit 0
fi
mkdir -p "$(dirname "$out")"
new=$(mktemp -d "$out.XXXXXX")
trap 'rm -rf "$new"' EXIT
packages=${2:-$new}

get() { # NAME URL SHA256 KEYFILE; downloads if needed, and always checks
    if [ -e "$packages/$1.rpm" ]; then
        template/verify.sh "$packages/$1.rpm" "$3" "$4"
        return
    fi
    [ -n "${told:-}" ] || echo "The template and its kernel are a download of about 860 MB," \
        "less what is already here. Unpacked they take about 3 GB in $out."
    told=1
    echo "downloading $2"
    # Under another name until it is checked, so that the next run fetches a broken one again.
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --retry 3 --output "$packages/$1.rpm.part" "$2"
    template/verify.sh "$packages/$1.rpm.part" "$3" "$4"
    mv "$packages/$1.rpm.part" "$packages/$1.rpm"
}
unpack() { # NAME PATTERN
    mkdir "$new/$1"
    rpm2cpio "$packages/$1.rpm" |
        (cd "$new/$1" && cpio --extract --quiet --make-directories --no-absolute-filenames "$2")
    [ "$packages" != "$new" ] || rm "$new/$1.rpm"
}

# Check every package before unpacking any.
get kernel "$kernel_url" "$kernel_sum" template/keys/fedora-44.asc
for i in "${!modules[@]}"; do
    get "${modules[i]}" "$modules_url/kernel-${modules[i]}-$kver.rpm" "${modules_sums[i]}" \
        template/keys/fedora-44.asc
done
for entry in "${network[@]}"; do
    read -r -d '' name sum url <<< "$entry" || true
    key=fedora-44
    [[ $url != https://yum.qubes-os.org/* ]] || key=qubes-4.3
    get "$name" "$url" "$sum" "template/keys/$key.asc"
done
get template "$template_url" "$template_sum" template/keys/qubes-4.3.asc

unpack kernel "./lib/modules/$kver/[mv]*" # vmlinuz, and two lists that depmod needs
mv "$new/kernel/lib/modules/$kver/vmlinuz" "$new/vmlinuz"
# rm -rf below: some files are read-only, and in a terminal rm -r would ask about each of them.
trees=("$new/kernel")
for name in "${modules[@]}"; do
    unpack "$name" './[el]*' # /etc and /lib
    trees+=("$new/$name")
done
template/modules.sh "$new/modules.img" "$from" "$kver" "${trees[@]}"
rm -rf "${trees[@]}"

# Only the files named in unpacked.sha256. A link becomes a copy of its file.
trees=()
for entry in "${network[@]}"; do
    unpack "${entry%% *}" './[eu]*' # /etc and /usr
    trees+=("$new/${entry%% *}")
done
mkdir "$new/all"
for tree in "${trees[@]}"; do cp -r "$tree/." "$new/all"; done
sed -n 's|.*  network/||p' "$sums" | while read -r file; do
    mkdir -p "$new/network/${file%/*}"
    cp -L "$new/all/$file" "$new/network/$file"
    chmod u=rwX,go=rX "$new/network/$file" # the test of the runner reads them as another user
done
rm -rf "${trees[@]}" "$new/all"

unpack template '*/root.img.part.*'
# The image is 20 GB with about 2.5 GB of data. --sparse keeps the holes.
cat "$new"/template/var/lib/qubes/vm-templates/fedora-44-minimal/root.img.part.* |
    tar --extract --sparse --no-same-owner --strip-components=4 --directory "$new" \
        builder/build/qubeized_images/fedora-44-minimal/root.img
chmod 444 "$new/root.img"
unpacked_ok "$new"

rm -rf "$new/template"
chmod 755 "$new"
mv "$new" "$out"
trap - EXIT
du -sh "$out"/*
