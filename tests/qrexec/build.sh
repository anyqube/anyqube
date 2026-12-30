#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Fetches the pinned qrexec and builds it, unchanged, against build/libvchan.so.
# Nothing is installed or started. HOST_ONLY=1 leaves out the agent, which needs PAM.
set -euo pipefail

URL=https://github.com/QubesOS/qubes-core-qrexec
COMMIT=e0e9458a9e3a439a4e81bed97fe6b0a8a5ec1770

root=$(cd "$(dirname "$0")/../.." && pwd)
out=$root/build/qrexec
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
make -C "$src/libqrexec" clean
make -C "$src/libqrexec" all
if [ "${HOST_ONLY:-0}" != 1 ]; then
    # Without PAM the agent would use su. Asking for it makes the build fail instead.
    make -C "$src/agent" clean
    make -C "$src/agent" HAVE_PAM_APPL=1 qrexec-agent qrexec-client-vm qrexec-fork-server
fi
make -C "$src/daemon" clean
make -C "$src/daemon" all
