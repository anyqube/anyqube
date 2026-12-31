#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Boots the template with a fake private disk that this test makes. Each boot must give exactly
# the expected report: the same failed services, and no trace of the file that the boot before
# wrote to /etc. A file in /home must survive a restart with the disks in another order, and
# a rebuild of the template: the test deletes build/template and unpacks it again from the
# packages of the first time. They are checked again, and a changed one is refused.
# Another boot, with a mount whose disk does not exist, must give another report.
# With missing, unknown or damaged disks the VM must stop and say why. It must not change
# them, unless only the repair program can find the damage. The host must see each repair.
set -euo pipefail
cd "$(dirname "$0")/../.."
expected=tests/template/expected-report.txt
tmp=$(mktemp -d)
packages=
trap 'wait; rm -rf "$tmp" "$packages"' EXIT
mkdir -p build
packages=$(mktemp -d build/packages.XXXXXX)

boot() { # NAME PRIVATE EXTRA_FILES [KERNEL_OPTIONS [QEMU_OPTIONS...]]; leaves the report in $tmp/NAME
    local log=build/template-boot-$1.log start=$SECONDS
    template/boot.sh "$2" "$3" "systemd.wants=anyqube-report.service ${4:-}" "${@:5}" > "$log" 2>&1 ||
        { tail -n 40 "$log"; echo "FAIL: boot $1 ended with an error" >&2; return 1; }
    tr -d '\r' < "$log" | grep -a '^ANYQUBE-' > "$tmp/$1.all" || true
    grep -vE '^ANYQUBE-(HOME|PRIVATE-NAME|OTHER-DISK) ' "$tmp/$1.all" > "$tmp/$1" || true
    echo "boot $1: ended after $((SECONDS - start)) s"
}

stops() { # NAME REASON PRIVATE EXTRA_FILES; the VM must stop before anyone can use /home
    local log=build/template-boot-stops-$1.log message="The VM did not start: $2"
    [ "$1" != cannot-run ] || message=$2 # then the VM itself gives no reason
    if template/boot.sh "$tmp/$3" "$4" systemd.wants=anyqube-report.service \
        > "$log" 2> "$tmp/$1.err"; then
        echo "FAIL: boot.sh gave no error: $1" >&2; exit 1
    fi
    cat "$tmp/$1.err" >> "$log"
    grep -qF "$message" "$tmp/$1.err" && ! grep -aq '^ANYQUBE-HOME' "$log" ||
        { tail -n 40 "$log"; echo "FAIL: the VM did not stop: $1" >&2; exit 1; }
    echo "stopped: $1: $2"
}
repairs() { # The damaged disk loses a file. The host must see its name, and the VM goes on.
    local log=build/template-boot-repairs.log
    template/boot.sh "$tmp/damaged.img" tests/template/files \
        systemd.wants=anyqube-report.service > "$log" 2> "$tmp/repairs.err" ||
        { tail -n 40 "$log"; echo "FAIL: the boot with a repair ended with an error" >&2; exit 1; }
    cat "$tmp/repairs.err" >> "$log"
    grep -q 'fsck.ext4: .*lost-file' "$tmp/repairs.err" &&
        grep -q 'has been repaired' "$tmp/repairs.err" &&
        grep -aq '^ANYQUBE-MOUNT /home anyqube-private' "$log" ||
        { cat "$tmp/repairs.err"; echo "FAIL: the host did not see the repair" >&2; exit 1; }
    echo "repaired, and the host sees which file was removed"
}
boot_expected() { # NAME [QEMU_OPTIONS...]; boots with the private disk of the test
    boot "$1" "$private" "${FILES:-tests/template/files}" "" "${@:2}"
    diff -u "$expected" "$tmp/$1" || { echo "FAIL: boot $1 gave another report" >&2; exit 1; }
}
check_kept() { # NAME DEVICE; the file of boot 1 is there, on a disk that had this name
    printf 'ANYQUBE-PRIVATE-NAME %s\nANYQUBE-HOME old %s\n' "$2" "$written" |
        diff - <(grep -E '^ANYQUBE-(HOME|PRIVATE-NAME) ' "$tmp/$1.all") ||
        { echo "FAIL: boot $1 did not find the file in /home" >&2; exit 1; }
    echo "boot $1: the file in /home is still there, private disk is $2"
}
refused() { # NAME REASON FILE:SERIAL...; only the root disk comes from boot.sh
    local log=build/template-boot-refused-$1.log reason=$2 options=() disk n=0
    shift 2
    for disk; do
        n=$((n + 1))
        options+=(-drive "if=none,id=test$n,format=raw,file=$tmp/${disk%:*}"
            -device "virtio-blk-pci,drive=test$n,serial=${disk#*:}")
    done
    (cd "$tmp" && sha256sum -- *.img) > "$tmp/before"
    if DISK_ORDER=root template/boot.sh none "" "" "${options[@]}" > "$log" 2> "$tmp/why"; then
        echo "FAIL: boot.sh gave no error: $reason" >&2; exit 1
    fi
    cat "$tmp/why" >> "$log"
    grep -qF "The VM did not start: $reason" "$tmp/why" && ! grep -aq 'systemd\[1\]' "$log" ||
        { tail -n 40 "$log"; echo "FAIL: not refused: $reason" >&2; exit 1; }
    (cd "$tmp" && sha256sum --check --quiet before) ||
        { echo "FAIL: a disk was changed: $reason" >&2; exit 1; }
    echo "refused, no disk changed: $reason"
}

rm -rf build/template
template/fetch.sh build/template "$packages"

for name in private other missing; do template/new-private.sh "$tmp/$name.img" 256M; done
private=$tmp/private.img
sum=$(sha256sum "$private")
if template/new-private.sh "$private" 256M 2> /dev/null || [ "$sum" != "$(sha256sum "$private")" ]; then
    echo "FAIL: new-private.sh replaced a disk" >&2; exit 1
fi
echo "refused: new-private.sh on a file that exists"

cp "$private" "$tmp/bare.img"
cp build/template/modules.img.sha256 "$tmp/modules.sum"
truncate --size 64M "$tmp"/{layer,swap,empty}.img
PATH=$PATH:/usr/sbin:/sbin mkswap "$tmp/swap.img" > /dev/null 2>&1
put() { printf data | dd of="$tmp/$1.img" bs=1 seek="$2" conv=notrunc status=none; } # NAME BYTE
cp "$tmp/layer.img" "$tmp/used-layer.img" && put used-layer $((64 * 1024 * 1024 - 5))
cp "$tmp/swap.img" "$tmp/used-swap.img" && put used-swap 40000000
cp "$tmp/swap.img" "$tmp/mixed-swap.img" && put mixed-swap 1080 # the ext4 signature is here
yes "not a file system" | head -c 64M > "$tmp/garbage.img" || true
cp "$private" "$tmp/short.img" && truncate --size 128M "$tmp/short.img"
cp "$private" "$tmp/bad-super.img" && put bad-super 1056
change() { # NAME COMMAND...; makes NAME.img, a private disk changed by these debugfs commands
    cp "$private" "$tmp/$1.img"
    printf '%s\n' "${@:2}" | PATH=$PATH:/usr/sbin:/sbin debugfs -w -f - "$tmp/$1.img" > /dev/null 2>&1
}
change bad-root 'clri <2>'
change home-file 'write AGENTS.md home'
change damaged 'write AGENTS.md lost-file' 'clri lost-file'
system=(layer.img:anyqube-layer swap.img:anyqube-swap)
good=private.img:anyqube-private
refused none "no disk has the serial 'anyqube-private'" "${system[@]}"
refused serial "disk vdd has the unknown serial 'other'" "${system[@]}" private.img:other
refused no-serial "disk vdd has the unknown serial ''" "${system[@]}" private.img:
refused extra "disk vde has the unknown serial 'other'" "${system[@]}" "$good" other.img:other
refused two "two disks have the serial 'anyqube-private'" "${system[@]}" "$good" \
    other.img:anyqube-private
PATH=$PATH:/usr/sbin:/sbin mkfs.ext4 -q "$tmp/no-label.img" 64M
refused no-label "the private disk does not have the label 'anyqube-private'" "${system[@]}" \
    no-label.img:anyqube-private
for name in empty garbage; do
    refused "$name" "the private disk is empty or has no ext4 file system" "${system[@]}" \
        "$name.img:anyqube-private"
done
refused short "the private disk is smaller than its file system" "${system[@]}" \
    short.img:anyqube-private
refused bad-super "the private disk is damaged: wrong checksum" "${system[@]}" \
    bad-super.img:anyqube-private
# The VM writes to these two, so a disk of another kind must not get their serials.
for name in other used-layer; do
    refused "layer-$name" "the layer disk already contains data" "$name.img:anyqube-layer" \
        "${system[1]}" "$good"
done
refused swap-other "the swap disk has no swap header" "${system[0]}" other.img:anyqube-swap "$good"
for name in used-swap mixed-swap; do
    refused "$name" "the swap disk already contains data" "${system[0]}" \
        "$name.img:anyqube-swap" "$good"
done
MODULES=none refused no-modules "no disk has the serial 'anyqube-modules'" "${system[@]}" "$good"
mkdir -p "$tmp/tree/lib/modules/6.19.10-other"
template/modules.sh "$tmp/other-kernel.img" test 6.19.10-other "$tmp/tree"
MODULES=$tmp/other-kernel.img refused other-kernel "the modules disk has no modules for the kernel" \
    "${system[@]}" "$good"
MODULES=$tmp/garbage.img refused bad-modules "the modules disk has no usable ext4 file system" \
    "${system[@]}" "$good"

cp -r tests/template/files "$tmp/files"
cat > "$tmp/files/etc/systemd/system/missing.mount" <<'UNIT'
[Mount]
What=/dev/missing
Where=/missing
UNIT
mkdir -p "$tmp/no-rw/etc"
echo "/dev/mapper/dmroot / ext4 defaults 1 1" > "$tmp/no-rw/etc/fstab" # has no /rw
cp -r tests/template/files/. "$tmp/no-rw"
mkdir -p "$tmp/cannot-run/etc/systemd/system/anyqube-private.service.d"
printf '[Service]\nExecStart=\nExecStart=/missing\n' \
    > "$tmp/cannot-run/etc/systemd/system/anyqube-private.service.d/test.conf"
cp -r tests/template/files/. "$tmp/cannot-run"
{
    boot missing "$tmp/missing.img" "$tmp/files" systemd.wants=missing.mount
    repairs
} &
missing=$!

boot_expected 1
written=$(sed -n 's/^ANYQUBE-HOME new //p' "$tmp/1.all")
[ -n "$written" ] || { echo "FAIL: boot 1 wrote no file in /home" >&2; exit 1; }
# Disks of other types, with the serial and the label of the private disk, must stay unchanged.
# Today they lack the attribute that our udev rules read, so the rules would ignore them even
# without asking for a virtio disk. A copy of the rules reads the serial that they do have.
cp -r tests/template/files "$tmp/rules"
mkdir -p "$tmp/rules/etc/udev/rules.d"
sed 's/ATTR{serial}/ENV{ID_SERIAL_SHORT}/' template/files/etc/udev/rules.d/90-anyqube.rules \
    > "$tmp/rules/etc/udev/rules.d/91-test.rules"
grep -q 'ENV{ID_SERIAL_SHORT}=="anyqube-private", SYMLINK+="xvdb"' "$tmp/rules/etc/udev/rules.d/91-test.rules"
grep -q 'ENV{ID_SERIAL_SHORT}=="anyqube-swap", SYMLINK+="xvdc1"' "$tmp/rules/etc/udev/rules.d/91-test.rules"
others=(-device virtio-scsi-pci -device qemu-xhci)
for type in nvme scsi-hd usb-storage; do
    cp "$tmp/bare.img" "$tmp/$type.img"
    others+=(-drive "if=none,id=$type,format=raw,file=$tmp/$type.img"
        -device "$type,drive=$type,serial=anyqube-private")
done
cp "$tmp/bare.img" "$tmp/nvme-swap.img" # the same for the rule of the swap disk
others+=(-drive "if=none,id=swap2,format=raw,file=$tmp/nvme-swap.img"
    -device "nvme,drive=swap2,serial=anyqube-swap")
FILES=$tmp/rules DISK_ORDER="private swap modules layer root" boot_expected 2 "${others[@]}"
check_kept 2 /dev/vda
[ "$(grep -cE '^ANYQUBE-OTHER-DISK [^ ]+ anyqube-private no name of ours$' "$tmp/2.all")" = 3 ] ||
    { cat "$tmp/2.all"; echo "FAIL: not three other disks, or one has a name of ours" >&2; exit 1; }
grep -q '^ANYQUBE-OTHER-DISK [^ ]* anyqube-swap no name of ours$' "$tmp/2.all" ||
    { cat "$tmp/2.all"; echo "FAIL: no other swap disk, or it has a name of ours" >&2; exit 1; }
for type in nvme scsi-hd usb-storage nvme-swap; do
    cmp "$tmp/bare.img" "$tmp/$type.img" || { echo "FAIL: $type was changed" >&2; exit 1; }
done
echo "Fedora sees an NVMe, a SCSI and a USB disk with our serial, and leaves them unchanged"
stops bad-root "the private disk could not be checked" bad-root.img tests/template/files
stops home-file "/home is not on the private disk" home-file.img tests/template/files
stops no-rw "/rw is not on the private disk" other.img "$tmp/no-rw"
stops cannot-run "The VM crashed or restarted" other.img "$tmp/cannot-run"

wait "$missing"
added=$(diff "$expected" "$tmp/missing" | grep '^[<>]' || true)
[ "$added" = "> ANYQUBE-NOT-STARTED dev-missing.device
> ANYQUBE-NOT-STARTED missing.mount" ] ||
    { echo "FAIL: the missing mount was not noticed, difference: '$added'" >&2; exit 1; }
echo "a unit that never started is noticed"

# The second time also shows that making the modules disk again gives the same file.
unmodified() { (cd build/template && sha256sum --check ../../template/unpacked.sha256 "$tmp/modules.sum"); }
unmodified
rm -rf build/template
refetch() { PATH="$tmp/bin:$PATH" template/fetch.sh "$1" "$packages" > "$tmp/fetch.log" 2>&1; }
mkdir "$tmp/bin" "$tmp/out"
printf '#!/bin/bash\necho "FAIL: a second download" >&2\nexit 1\n' > "$tmp/bin/curl"
printf '#!/bin/bash\necho "FAIL: unpacked a changed package" >&2\nexit 1\n' > "$tmp/bin/rpm2cpio"
chmod +x "$tmp"/bin/*
for package in "$packages"/*.rpm; do
    last() { dd of="$package" bs=1 seek=$(($(stat -c %s "$package") - 1)) conv=notrunc status=none; }
    tail -c 1 "$package" > "$tmp/byte"
    LC_ALL=C tr '\000-\377' '\001-\377\000' < "$tmp/byte" | last
    if refetch "$tmp/out/template"; then
        echo "FAIL: fetch.sh accepted a changed package: $package" >&2; exit 1
    fi
    grep -qF "$package: FAILED" "$tmp/fetch.log" && ! grep -q '^FAIL' "$tmp/fetch.log" &&
        [ -z "$(ls -A "$tmp/out")" ] ||
        { cat "$tmp/fetch.log"; echo "FAIL: not refused before unpacking: $package" >&2; exit 1; }
    last < "$tmp/byte"
    echo "refused before unpacking: ${package##*/} was changed after the download"
done
# The new packages are the first ones that need the key of Qubes OS. Give them another key.
cat > "$tmp/bin/rpmkeys" <<STUB
#!/bin/bash
exec $(command -v rpmkeys) "\${@/%qubes-4.3.asc/fedora-44.asc}"
STUB
chmod +x "$tmp/bin/rpmkeys"
if refetch "$tmp/out/template"; then
    echo "FAIL: fetch.sh accepted a package signed by another key" >&2; exit 1
fi
grep -q 'qubes-core-agent-networking.rpm:.* NOT OK' "$tmp/fetch.log" &&
    ! grep -q '^FAIL' "$tmp/fetch.log" && [ -z "$(ls -A "$tmp/out")" ] ||
    { cat "$tmp/fetch.log"; echo "FAIL: a wrong signature was not refused before unpacking" >&2; exit 1; }
echo "refused before unpacking: a package signed by another key"
rm "$tmp/bin/rpmkeys" "$tmp/bin/rpm2cpio"
refetch build/template || { cat "$tmp/fetch.log"; echo "FAIL: no second unpacking" >&2; exit 1; }
cat "$tmp/fetch.log"
for package in "$packages"/*.rpm; do
    grep -qxF "$package: digests signatures OK" "$tmp/fetch.log" ||
        { echo "FAIL: the signature was not checked again: $package" >&2; exit 1; }
done
DISK_ORDER="swap private root layer" boot_expected 3
check_kept 3 /dev/vdb
unmodified
echo "PASS: the template boots, forgets changes, keeps /home, and is unmodified"
