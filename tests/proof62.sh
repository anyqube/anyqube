#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Temporary, for the pull request of issue 62: breaks things on purpose and shows what the
# tests say. The next commit removes this file.
set -euo pipefail
cd "$(dirname "$0")/.."
change() { # FILE OLD NEW
    python3 -c '
import sys
name, old, new = sys.argv[1:]
text = open(name).read()
assert text.count(old) == 1, (name, text.count(old))
open(name, "w").write(text.replace(old, new))' "$@"
}
undo() { git checkout -q -- runner tests; }
must_fail() { # NAME TEXT COMMAND...; the command must fail and say TEXT
    local name=$1 text=$2; shift 2
    if "$@" > "/tmp/$name.log" 2>&1; then echo "PROOF BAD: $name passed"; exit 1; fi
    grep -qF -- "$text" "/tmp/$name.log" || { tail -n 40 "/tmp/$name.log"; echo "PROOF BAD: $name"; exit 1; }
    echo "PROOF: $name: $(grep -m 1 -F -- "$text" "/tmp/$name.log" | cut -c1-300)"
}
no_download() { # makes a PATH where curl fails, and with "all" also the program that unpacks
    mkdir -p /tmp/no
    printf '#!/bin/bash\necho "FAIL: a download" >&2\nexit 1\n' > /tmp/no/curl
    [ "${1:-}" != all ] || printf '#!/bin/bash\necho "FAIL: unpacked a package" >&2\nexit 1\n' > /tmp/no/rpm2cpio
    chmod +x /tmp/no/*
}
case $1 in
full)
    change runner/qemu.py '            self.control.send("cont")' '            pass'
    must_fail full-never-continues "FAIL: with space the runner says that the qube continues" tests/runner/run.sh full; undo
    change runner/qemu.py 'say(f"the disk with {self.place or' 'str(f"the disk with {self.place or'
    must_fail full-not-said "FAIL: the runner says that the qube is paused" tests/runner/run.sh full; undo
    change runner/qemu.py 'werror=enospc' 'werror=report'
    must_fail full-error-instead-of-pause "FAIL: the runner says that the qube is paused" tests/runner/run.sh full; undo
    change tests/runner/guest.c '    snprintf(text, sizeof(text), "/data/%s", name);' '    words[1000] ^= 1;
    snprintf(text, sizeof(text), "/data/%s", name);'
    cc -std=c11 -O2 -g -Itests/vsock -Ibuild/qubesdb/src/include tests/runner/guest.c \
        -Lbuild/qubesdb/src/client -lqubesdb -o build/runner_test
    must_fail full-one-wrong-bit "FAIL:   and first holds the right data" tests/runner/run.sh full; undo ;;
qrexec) # a process of another qube, and one with the name of the qube that never answers
    for name in b c; do
        change tests/runner/check_disks.py '    b.runner.kill()
    cut_off("the runner is killed", clients)' "    left = subprocess.Popen([\"qubesdb-daemon\", \"-c\", \"import time; time.sleep(300)\", \"$name\"],
                            executable=sys.executable)
    time.sleep(1)
    print(\"PROOF: the leftover of $name is process\", left.pid)
    b.runner.kill()
    cut_off(\"the runner is killed\", clients)"
        must_fail "qrexec-leftover-$name" "FAIL:   and nothing is left but the call that waits" tests/runner/run.sh qrexec
        grep 'PROOF:' "/tmp/qrexec-leftover-$name.log"; undo
    done ;;
packages) # build/packages is full now
    no_download all
    cp build/packages/libmnl.rpm /tmp/good.rpm
    printf X | dd of=build/packages/libmnl.rpm bs=1 seek=1000 conv=notrunc status=none
    rm -rf build/template
    for target in 'test-runner-fedora FEDORA_TESTS=terminal' 'test-runner-fedora FEDORA_TESTS=windows' test-template; do
        # shellcheck disable=SC2086
        PATH=/tmp/no:$PATH must_fail "changed-package-${target//[ =]/-}" "libmnl.rpm: FAILED" make $target PACKAGES=build/packages
        if grep 'FAIL: ' "/tmp/changed-package-${target//[ =]/-}.log"; then echo "PROOF BAD"; exit 1; fi
        [ ! -e build/template ]
    done
    cp /tmp/good.rpm build/packages/libmnl.rpm
    rm /tmp/no/rpm2cpio
    for target in 'test-runner-fedora FEDORA_TESTS=terminal' test-template; do
        # shellcheck disable=SC2086
        PATH=/tmp/no:$PATH make $target PACKAGES=build/packages > /tmp/filled.log 2>&1 || { tail -n 40 /tmp/filled.log; exit 1; }
        echo "PROOF: $target with filled packages and no curl: passed, $(grep -c '^downloading' /tmp/filled.log || true) downloads, $(grep -c 'digests signatures OK' /tmp/filled.log) signatures checked"
    done ;;
esac
