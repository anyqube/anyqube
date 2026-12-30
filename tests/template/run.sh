#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Boots the template twice. Each boot must give exactly the expected report: the same
# failed services, and no trace of the file that the boot before wrote to /etc.
# A third boot, with a mount whose disk does not exist, must give another report.
set -euo pipefail
cd "$(dirname "$0")/../.."
expected=tests/template/expected-report.txt
tmp=$(mktemp -d)
trap 'wait; rm -rf "$tmp"' EXIT

boot() { # NAME EXTRA_FILES [KERNEL_OPTIONS]; leaves the report in $tmp/NAME
    local log=build/template-boot-$1.log start=$SECONDS
    template/boot.sh "$2" "systemd.wants=anyqube-report.service ${3:-}" > "$log" 2>&1 ||
        { tail -n 40 "$log"; echo "FAIL: boot $1 ended with an error" >&2; return 1; }
    tr -d '\r' < "$log" | grep -a '^ANYQUBE-' > "$tmp/$1" || true
    echo "boot $1: ended after $((SECONDS - start)) s"
}

cp -r tests/template/files "$tmp/files"
cat > "$tmp/files/etc/systemd/system/missing.mount" <<'UNIT'
[Mount]
What=/dev/missing
Where=/missing
UNIT
boot missing "$tmp/files" systemd.wants=missing.mount &
missing=$!

for n in 1 2; do
    boot "$n" tests/template/files
    diff -u "$expected" "$tmp/$n" ||
        { echo "FAIL: boot $n gave another report" >&2; exit 1; }
done

wait "$missing"
added=$(diff "$expected" "$tmp/missing" | grep '^[<>]' || true)
[ "$added" = "> ANYQUBE-NOT-STARTED dev-missing.device
> ANYQUBE-NOT-STARTED missing.mount" ] ||
    { echo "FAIL: the missing mount was not noticed, difference: '$added'" >&2; exit 1; }
echo "a unit that never started is noticed"

(cd build/template && sha256sum --check ../../template/unpacked.sha256)
echo "PASS: the template boots, forgets changes, and is unmodified"
