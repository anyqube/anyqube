#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Checks that bad packages are refused. Uses small fake packages and a throwaway key.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'gpgconf --homedir "$tmp/gpg" --kill all; rm -rf "$tmp"' EXIT

mkdir -m 700 "$tmp/gpg"
gpg="gpg --homedir $tmp/gpg --batch --quiet"
$gpg --passphrase '' --quick-generate-key 'Fake test key' rsa3072 sign never 2> /dev/null
$gpg --armor --export > "$tmp/fake.asc"

cat > "$tmp/fake.spec" <<'SPEC'
Name: fake
Version: 1
Release: 1
Summary: Fake package
License: None
BuildArch: noarch
%description
Fake package
%files
SPEC
rpmbuild --quiet --define "_topdir $tmp/rpm" -bb "$tmp/fake.spec"
cp "$tmp"/rpm/RPMS/noarch/*.rpm "$tmp/unsigned.rpm"
cp "$tmp/unsigned.rpm" "$tmp/signed.rpm"
rpmsign --define "_gpg_path $tmp/gpg" --define "_gpg_name Fake test key" \
    --addsign "$tmp/signed.rpm" > /dev/null
# The last byte belongs to the content, which the signed header protects.
cp "$tmp/signed.rpm" "$tmp/changed.rpm"
printf 'X' | dd of="$tmp/changed.rpm" bs=1 conv=notrunc status=none \
    seek=$(($(stat -c %s "$tmp/changed.rpm") - 1))

sum() { sha256sum "$1" | cut -d' ' -f1; }
refused() { # WHAT PACKAGE SHA256 KEYFILE
    if template/verify.sh "${@:2}" > "$tmp/log" 2>&1; then
        echo "FAIL: accepted $1" >&2; exit 1
    fi
    echo "refused: $1"
}
template/verify.sh "$tmp/signed.rpm" "$(sum "$tmp/signed.rpm")" "$tmp/fake.asc" > /dev/null
echo "accepted: good package"
refused "wrong checksum" "$tmp/signed.rpm" "$(sum "$tmp/unsigned.rpm")" "$tmp/fake.asc"
for key in template/keys/*.asc; do
    refused "signed by another key than $key" \
        "$tmp/signed.rpm" "$(sum "$tmp/signed.rpm")" "$key"
done
refused "no signature" "$tmp/unsigned.rpm" "$(sum "$tmp/unsigned.rpm")" "$tmp/fake.asc"
refused "changed content" "$tmp/changed.rpm" "$(sum "$tmp/changed.rpm")" "$tmp/fake.asc"

# The fetch script itself must stop and leave nothing behind.
mkdir "$tmp/bin"
cat > "$tmp/bin/curl" <<'CURL'
#!/bin/bash
while [ "$1" != --output ]; do shift; done
echo "not the real file" > "$2"
CURL
chmod +x "$tmp/bin/curl"
if PATH="$tmp/bin:$PATH" template/fetch.sh "$tmp/out/template" > "$tmp/log" 2>&1; then
    echo "FAIL: fetch.sh accepted a wrong download" >&2; exit 1
fi
grep -q 'checksum did NOT match' "$tmp/log" || { cat "$tmp/log" >&2; exit 1; }
[ -z "$(ls -A "$tmp/out")" ] || { echo "FAIL: fetch.sh left files behind" >&2; exit 1; }
echo "refused: fetch.sh with a wrong download"

# With a directory for the packages, the next run must download a wrong or broken-off one again.
sed 's/^echo .*/&; exit 18/' "$tmp/bin/curl" > "$tmp/broken" # curl's code for a part of a file
chmod +x "$tmp/broken"
for what in wrong broken-off; do
    [ "$what" = wrong ] || mv "$tmp/broken" "$tmp/bin/curl"
    mkdir "$tmp/kept"
    for run in first second; do
        if PATH="$tmp/bin:$PATH" template/fetch.sh "$tmp/out/template" "$tmp/kept" > "$tmp/log" 2>&1; then
            echo "FAIL: fetch.sh accepted a $what download" >&2; exit 1
        fi
        grep -q '^downloading .*/kernel-core-' "$tmp/log" && [ -z "$(ls -A "$tmp/out")" ] ||
            { cat "$tmp/log" >&2; echo "FAIL: the $run run did not download again: $what" >&2; exit 1; }
    done
    rm -r "$tmp/kept"
    echo "downloaded again: a $what package of the run before"
done

# Output of an earlier run that is old, damaged or incomplete is not accepted either.
mkdir "$tmp/old" "$tmp/partial"
echo "old" | tee "$tmp/old/root.img" "$tmp/old/vmlinuz" > "$tmp/partial/root.img"
for dir in old partial; do
    cp -r "$tmp/$dir" "$tmp/before"
    if template/fetch.sh "$tmp/$dir" > "$tmp/log" 2>&1; then
        echo "FAIL: fetch.sh accepted $dir output" >&2; exit 1
    fi
    grep -q 'old or damaged' "$tmp/log" || { cat "$tmp/log" >&2; exit 1; }
    diff -r "$tmp/before" "$tmp/$dir" # it must not delete anything
    rm -r "$tmp/before"
    echo "refused: $dir output of an earlier run"
done

# The same for the modules disk, here with a small fake tree. Made twice, it is the same.
disk=$tmp/modules/modules.img
mkdir -p "$tmp/tree/lib/modules/1.2.3" "$tmp/modules" "$tmp/again"
echo "a file" > "$tmp/tree/lib/modules/1.2.3/file"
template/modules.sh "$disk" new 1.2.3 "$tmp/tree"
sleep 1 # so that a time in the disk would differ
touch "$tmp/tree/lib/modules/1.2.3/file"
template/modules.sh "$tmp/again/modules.img" new 1.2.3 "$tmp/tree"
cmp "$disk" "$tmp/again/modules.img"
template/modules.sh "$disk" new
echo "accepted: good modules disk, twice the same"
no_disk() { # WHAT FROM
    if template/modules.sh "$disk" "$2" > "$tmp/log" 2>&1; then
        echo "FAIL: accepted $1" >&2; exit 1
    fi
    echo "refused: $1"
}
no_disk "modules disk made from other packages" old
chmod u+w "$disk"
printf X | dd of="$disk" bs=1 seek=100000000 conv=notrunc status=none
no_disk "damaged modules disk" new
rm "$disk.sha256"
no_disk "modules disk without a checksum" new
