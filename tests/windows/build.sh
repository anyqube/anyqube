#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Fetches the pinned qubes-guid, applies our patches and builds it against build/libvchan.so.
# Nothing is installed or started.
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
out=$root/build/windows
patches=$root/patches/qubes-gui-daemon

fetch() { # NAME, COMMIT: sources of Qubes OS without changes
    local src=$out/$1
    if [ "$(git -C "$src" rev-parse HEAD 2>/dev/null)" != "$2" ]; then
        rm -rf "$src"
        git init -q "$src"
        git -C "$src" fetch -q --depth 1 "https://github.com/QubesOS/qubes-$1" "$2"
    fi
    git -C "$src" -c advice.detachedHead=false checkout -q -f "$2"
    git -C "$src" clean -qfdx
}
# The tags v4.3.21, v4.3.1 and v4.3.20. Their signatures were checked when they were pinned.
fetch gui-daemon 89e98a401e7da1ae8958dd0f502f3a8a95c6afd9
fetch gui-common 66b879e36d6cd2a01271fc8d4c2c0f3be85d0029
fetch linux-utils 252cbdb3450b91e5ca24ea51db193a0de5bb1332

if grep -h '^+' "$patches"/*.patch | grep -iE 'xen|gnt'; then
    echo "FAIL: a patch adds Xen code" >&2
    exit 1
fi
for patch in "$patches"/*.patch; do
    git -C "$out/gui-daemon" apply "$patch"
done

mkdir -p "$out/include/qubes"
cp "$out/linux-utils/qrexec-lib/pure.h" "$out/include/qubes/"
cp "$out"/gui-common/include/*.h "$out/include/"
cat > "$out/vchan.pc" <<EOF
Name: vchan
Description: vchan over vsock, for the test only
Version: 0
Cflags: -I$root/vchan-vsock
Libs: -L$root/build -lvchan
EOF
export PKG_CONFIG_PATH=$out C_INCLUDE_PATH=$out/include LIBRARY_PATH=$out
# The table in the sources is up to date. Making it again needs one more library.
make -C "$out/linux-utils/qrexec-lib" NO_REBUILD_TABLE=1 libqubes-pure.so.0 libqubes-pure.so
cp -P "$out"/linux-utils/qrexec-lib/libqubes-pure.so* "$out/"
make -C "$out/gui-daemon/gui-daemon" qubes-guid
cp "$out/gui-daemon/gui-daemon/qubes-guid" "$out/"

libraries=$(LD_LIBRARY_PATH=$root/build:$out ldd "$out/qubes-guid")
if grep -rn 'include <xen' "$out/gui-daemon/gui-daemon" || grep -iE 'xen|not found' <<< "$libraries"; then
    echo "FAIL: qubes-guid needs Xen, or a library is missing" >&2
    exit 1
fi
echo "ok: qubes-guid is built without Xen"
