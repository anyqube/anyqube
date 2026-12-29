#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Fetches the pinned QubesDB and builds it, unchanged, against build/libvchan.so.
# Nothing is installed.
set -euo pipefail

URL=https://github.com/QubesOS/qubes-core-qubesdb
COMMIT=f018c1646439f1c1ae9a655798e87d6211ca864f

root=$(cd "$(dirname "$0")/../.." && pwd)
out=$root/build/qubesdb
src=$out/src

if [ "$(git -C "$src" rev-parse HEAD 2>/dev/null)" != "$COMMIT" ]; then
    rm -rf "$src"
    git init -q "$src"
    git -C "$src" fetch -q --depth 1 "$URL" "$COMMIT"
    git -C "$src" -c advice.detachedHead=false checkout -q "$COMMIT"
fi
if ! git -C "$src" diff --quiet HEAD; then
    echo "$src differs from upstream $COMMIT" >&2
    exit 1
fi

cat > "$out/vchan.pc" <<EOF
Name: vchan
Description: vchan over vsock, for the test only
Version: 0
Cflags: -I$root/vchan-vsock
Libs: -L$root/build -lvchan
EOF
export PKG_CONFIG_PATH=$out
# Objects do not depend on libvchan.h upstream, so always start clean.
for part in daemon client; do
    make -C "$src/$part" clean
    make -C "$src/$part" SYSTEMD="${SYSTEMD:-0}"
done
