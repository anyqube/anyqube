#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs a host daemon and a qube daemon of QubesDB and passes settings between them.
# Both run in private namespaces with their own /run and /var/log. See guard.sh.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
build=$(cd "$here/../../build" && pwd)

own_sockets() { stat -c '%i %F %Y %n' /var/run/qubes/qubesdb* 2>/dev/null || true; }

if [ "${1:-}" != inside ]; then
    if [ "$(id -u)" = 0 ]; then
        echo "do not run this as root" >&2
        exit 1
    fi
    if "$here/guard.sh" 2>/dev/null; then
        echo "FAIL: the guard would allow a daemon on this computer itself" >&2
        exit 1
    fi
    before=$(own_sockets)
    status=0
    # shellcheck disable=SC2016
    timeout 120 unshare --user --map-root-user --mount --net --pid --fork \
        --kill-child --mount-proc bash -euc '
            for dir in /run /var/log; do
                mount -t tmpfs tmpfs "$dir"
                mkdir "$dir/qubes"
                # Private /run alone must not be enough.
                if "$1/guard.sh" 2>/dev/null; then echo "FAIL: guard" >&2; exit 1; fi
                mount -t tmpfs tmpfs "$dir/qubes"
            done
            exec "$1/run.sh" inside' - "$here" || status=$?
    after=$(own_sockets)
    if [ "$before" != "$after" ]; then
        printf 'FAIL: QubesDB sockets of this computer changed\n%s\n%s\n' \
            "$before" "$after" >&2
        exit 1
    fi
    printf 'QubesDB sockets of this computer, unchanged:\n%s\n' "${after:-none}"
    exit "$status"
fi

"$here/guard.sh"

CID=4242
daemon=$build/qubesdb/src/daemon/qubesdb-daemon
client=$build/qubesdb/src/client
log=/var/log/qubes

fail() {
    echo "FAIL: $1" >&2
    tail -n 30 "$log"/*.log >&2 || true
    exit 1
}
pass() { echo "ok: $1"; }

# The daemon goes to the background when it is ready, and fails if it cannot start.
start() { # own CID, CID others see, arguments of the daemon
    local own=$1 seen=$2
    shift 2
    STANDIN_CID=$own STANDIN_SEEN_CID=$seen LD_LIBRARY_PATH=$build \
        LD_PRELOAD=$build/standin.so timeout 20 "$daemon" "$@"
}
start_host() { start 2 2 "$CID" "$1"; } # name of the qube
start_qube() { start "$CID" "${1:-$CID}" 0; }
stop() { # exact arguments of the daemon
    local pid
    pid=$(pgrep -xf "$daemon $1") || fail "no daemon '$1' to stop"
    kill "$pid"
    for _ in {1..100}; do
        kill -0 "$pid" 2>/dev/null || return 0
        sleep 0.1
    done
    fail "daemon '$1' did not exit"
}

qdb() { LD_LIBRARY_PATH=$client timeout 10 "$client/qubesdb-cmd" -c "$@"; }
host_write() { qdb write -d fake-qube "$@" || fail "write $1"; }
expect() { # what, path, value: the qube must read the value within 10 seconds
    local got=
    for _ in {1..100}; do
        got=$(qdb read -q "$2" 2>/dev/null) || true
        if [ "$got" = "$3" ]; then pass "$1"; return; fi
        sleep 0.1
    done
    fail "$1: $2 is '$got', not '$3'"
}

if grep -q STANDIN_CID "$build/libvchan.so"; then fail "stand-in is in the library"; fi
pass "the normal library does not contain the stand-in"

start_host fake-qube || fail "host daemon did not start"
host_write /name fake-qube /changing first

if start_qube 4243 2>/dev/null; then fail "a peer with the wrong CID was served"; fi
grep -q "connection from CID 4243" "$log/qubesdb.fake-qube.log" ||
    fail "the peer with the wrong CID never reached the host"
if qdb read -q /name; then fail "a peer with the wrong CID got a setting"; fi
pass "a peer with the wrong CID gets no settings"

if start_host second 2>/dev/null; then fail "a second host daemon started"; fi
grep -q "Address already in use" "$log/qubesdb.second.log" ||
    fail "the second host daemon failed for another reason"
# Only while the first one waits for the qube: see docs/design.md.
pass "a second host daemon fails to start while the first waits for the qube"

start_qube || fail "qube daemon did not start"
[ "$(qdb read /name)" = fake-qube ] || fail "early setting"
pass "a setting written before the qube daemon starts"
host_write /changing second
expect "a setting changed later" /changing second

stop "$CID fake-qube"
start_host fake-qube || fail "host daemon did not restart"
host_write /name renamed /new yes
expect "a new value after the host daemon restarts" /name renamed
expect "a new setting after the host daemon restarts" /new yes

stop 0
stop "$CID fake-qube"
pass "both daemons stop when asked"
