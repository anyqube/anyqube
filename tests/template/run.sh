#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Boots the template twice. Each boot must give exactly the expected report: the same
# failed services, and no trace of the file that the boot before wrote to /etc.
set -euo pipefail
cd "$(dirname "$0")/../.."

for boot in 1 2; do
    log=build/template-boot-$boot.log
    start=$SECONDS
    template/boot.sh tests/template/files systemd.wants=anyqube-report.service > "$log" 2>&1 ||
        { tail -n 40 "$log"; echo "FAIL: boot $boot ended with an error" >&2; exit 1; }
    tr -d '\r' < "$log" | grep -a '^ANYQUBE-' |
        diff -u tests/template/expected-report.txt - ||
        { tail -n 40 "$log"; echo "FAIL: boot $boot gave another report" >&2; exit 1; }
    echo "boot $boot: report as expected after $((SECONDS - start)) s"
done
(cd build/template && sha256sum --check root.img.sha256)
echo "PASS: the template boots, forgets changes, and is unmodified"
