#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Usage: 01-start-fedora.sh [--remove]
# Starts Fedora on this computer, lets it keep a file, stops it, and looks for the file again.
# --remove deletes everything that this script made. See README.md.
# It changes nothing outside build/manual, except that it may load a kernel module.
set -Eeuo pipefail
unset CDPATH # it would let cd go to another copy of this repository
script=$(realpath "$0") typed=$(realpath -s "$0")
cd "${script%/*}/../.."
tests/manual/refuse-on-qubes.sh # must stay first
umask 022
PATH=$PATH:/usr/sbin:/sbin

shared=$(pwd -P)/build/manual # the template, for all scripts in this folder
own=$shared/01-start-fedora
source=$shared/source # a copy of our programs. They are built and run there.
name=my-fedora # the name of the settings file is the name of the qube
limit=180 # seconds that Fedora has for each start
hold='' root_part='' started='' step='' locked='' told='' line=''

say() { printf '\n== %s\n' "$*"; }
stop() { told=yes; printf '\n%s\n' "$*" >&2; exit 1; }
yes_to() { # QUESTION; anything but yes stops this script
    local answer=
    read -r -p "$1 [y/N] " answer || true
    [[ $answer = [yY]* ]] || stop "You did not say yes, so this script stops."
}
ask_root() { # REASON COMMAND...; every sudo in this folder comes after this question
    printf '\n%s\n   $ %s\n' "$1" "${*:2}"
    yes_to "Run this command as root?"
}

finish() { # runs at every end of this script, also after Ctrl-C
    local status=$? result=FAIL
    set +e
    trap - ERR
    trap '' INT TERM HUP
    # The first kill is for the case that setsid did not run yet.
    [ -z "$step" ] || { kill "$step"; kill -- "-$step"; wait "$step"; } 2> /dev/null
    stop_fedora
    [ -z "$locked" ] || remove_leftovers
    case $status in
        0) ;;
        129 | 130 | 143) printf '\nYou stopped this script.\n' ;;
        *) [ -n "$told" ] || printf '\nAn unexpected error stopped this script%s.\n' \
            "${line:+ in line $line of $script}" ;;
    esac
    [ -z "$started" ] || check_traces || status=1
    [ "$status" != 0 ] || result=PASS
    if [ "$status" != 0 ] || [ -n "$started" ]; then
        printf '\nNothing is left running.\n%s. The logs are in %s\n' "$result" "$own"
    fi
    exit "$status"
}

our_files() { # in the real folders, which must stay as they are
    # Some folders there are closed to a normal user. find then fails, and names them.
    { LC_ALL=C find /run /var/log /var/tmp -xdev \( -iname '*anyqube*' -o -iname '*qubes*' \) \
        2> "$own/not-read.txt" || true; } | sort
}

check_traces() {
    local after closed
    after=$(our_files)
    closed=$(wc -l < "$own/not-read.txt")
    if [ "$before" != "$after" ]; then
        echo "Our files in /run, /var/log or /var/tmp changed:"
        diff <(echo "$before") <(echo "$after")
        return 1
    fi
    printf '\nNo file with our name is new or gone in /run, /var/log and /var/tmp.\n'
    [ "$closed" = 0 ] || echo "But $closed folders or files there could not be read, so this" \
        "script cannot tell for them. They are listed in $own/not-read.txt"
    [ -z "$(find "$shared" -user root -print -quit)" ] ||
        { echo "Files in $shared belong to root."; return 1; }
}

remove_leftovers() { # of a run that was cut off
    rm -rf "$shared/tmp" "$shared"/template.??????
}

run_step() { # COMMAND...; for long ones. Bash ends a wait at once when the terminal closes.
    setsid "$@" < /dev/null &
    step=$!
    local status=0
    wait "$step" || status=$?
    step=''
    return "$status"
}

check_computer() {
    local missing=() package
    command -v dpkg-query > /dev/null || stop "This script needs Ubuntu 24.04."
    for package in qemu-system-x86 gcc libc6-dev make git pkg-config libsystemd-dev cpio rpm \
        curl ca-certificates kmod e2fsprogs python3; do
        [ "$(dpkg-query -W -f '${db:Status-Status}' "$package" 2> /dev/null)" = installed ] ||
            missing+=("$package")
    done
    [ -e /sys/module/vhost_vsock ] || modprobe --dry-run --quiet vhost_vsock 2> /dev/null ||
        missing+=("linux-modules-extra-$(uname -r)")
    [ ${#missing[@]} = 0 ] || echo "Something is missing. This command installs it:
    sudo apt install ${missing[*]}" >&2
    [ -e /dev/kvm ] || echo "/dev/kvm is missing, so this computer cannot run VMs now.
Turn on virtualization (Intel VT-x or AMD SVM) in the BIOS settings. No package helps." >&2
    [ ${#missing[@]} = 0 ] && [ -e /dev/kvm ] || stop "Nothing was started or changed."
    zone=$(PYTHONPATH=runner python3 -Bc 'import run; print(run.host_zone())' 2> /dev/null) ||
        stop "The time zone of this computer is unknown. Set it in the system settings."
}

copy_programs() { # new at every run. Only what was built there before stays.
    remove_leftovers
    rm -rf "$own"
    # A link could lead our changes to files outside this folder.
    link=$(find "$shared" \( -type l -o -type f -links +1 \) -print -quit)
    [ -z "$link" ] || stop "$link is a link. This script does not use links here. Use --remove."
    mkdir -p "$own" "$source" "$shared/tmp"
    export TMPDIR=$shared/tmp
    find "$source" -mindepth 1 -maxdepth 1 ! -name build -exec rm -rf {} +
    cp -r Makefile runner template tests vchan-vsock "$source"
    chmod -R a+rX "$source" # QubesDB runs there, as a user of its own
    cd "$source"
}

get_template() {
    if [ ! -e "$shared/template" ]; then
        [ "$(df --output=avail -B1G . | tail -1)" -ge 8 ] ||
            stop "The template needs 8 GB of free space here while it is unpacked."
        say "Fedora must be downloaded once: about 850 MB, from qubes-os.org and fedoraproject.org."
        yes_to "Download it now?"
    fi
    say "Getting and checking Fedora. Unpacking takes some minutes and shows nothing."
    run_step template/fetch.sh "$shared/template" || stop "That failed. If the template is damaged, use --remove."
}

build() {
    say "Building our own programs. Nothing is installed."
    if ! run_step bash -c 'make build/libvchan.so build/template_init &&
        SYSTEMD=1 tests/qubesdb/build.sh' > "$own/build.log" 2>&1; then
        tail -n 20 "$own/build.log" >&2
        stop "The build failed. The log is $own/build.log"
    fi
    say "Making a new, empty, fake private disk. It is a file, and Fedora keeps /home in it."
    template/new-private.sh "$own/private.img" 256M
    # These files make Fedora report by itself, because it takes no commands yet.
    template/initramfs.sh "$own/initramfs" tests/runner/fedora-files
    python3 -c 'import json, sys; print(json.dumps({"version": 1, "memory": 2048,
        **dict(word.split("=", 1) for word in sys.argv[1:])}))' \
        "kernel=$shared/template/vmlinuz" "initrd=$own/initramfs" "private=$own/private.img" \
        "template=$shared/template/root.img" "modules=$shared/template/modules.img" > "$own/$name"
}

report() { # LOG WORD; what Fedora says about WORD. Only printable text gets to the terminal.
    tr -d '\r' < "$1" | LC_ALL=C grep -a -m1 -E "^ANYQUBE-$2 [ -~]{1,200}\$"
}

start_fedora() { # LOG; sets found, wrote and settings
    local log=$1 command end=
    : > "$log"
    command=(sudo tests/runner/private.sh "$shared/tmp" "$(id -u):$(id -g)"
        tests/manual/run-private.sh "$own/$name" "$log")
    ask_root "Root is needed to start Fedora and its helper programs as separate users with few rights,
and to open /dev/vhost-vsock, the connection to Fedora. The command gives them a private
/run, /var/log and /var/tmp. It changes only files in $shared" "${command[@]}"
    # Fedora runs as long as this pipe is open. The end of this script closes it in any case.
    exec {hold}> >(exec "${command[@]}")
    root_part=$!
    until work=$(report "$log" 'WORK (nothing|[0-9a-f-]{36})'); do
        [ -e "/proc/$root_part" ] || stop "Fedora did not start, or it ended early."
        # run-private.sh writes the first line, after sudo got the password.
        [ -n "$end" ] || [ ! -s "$log" ] || end=$((SECONDS + limit))
        [ $SECONDS -lt "${end:-$((SECONDS + 1))}" ] ||
            stop "Fedora did not report within $limit seconds."
        sleep 1
    done
    read -r _ found wrote <<< "$work"
    settings=$(report "$log" SETTINGS)
}

stop_fedora() { # fails if Fedora did not stop cleanly
    [ -n "$root_part" ] || return 0
    [ -z "$hold" ] || exec {hold}>&-
    hold=''
    local status=0
    wait "$root_part" || status=$? # Ctrl-C can end this wait. Then finish waits again.
    root_part=''
    return "$status"
}

check_settings() {
    local fedora_name fedora_zone
    read -r _ fedora_name _ fedora_zone _ <<< "$settings"
    echo "   Name:      you see $fedora_name, and it should be $name"
    echo "   Time zone: you see $fedora_zone, and it should be $zone, as on this computer"
    [ "$fedora_name $fedora_zone" = "$name $zone" ] || stop "Fedora has other settings."
}

trap 'line=$LINENO' ERR
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
[ "$(id -u)" != 0 ] || stop "Run this without sudo. It asks for sudo itself, and shows why."
# If a link leads here from another copy, the person may mean the folder of that copy.
[ "$(realpath "${typed%/tests/manual/*}")" = "$(pwd -P)" ] ||
    stop "$typed is a link to $script. Start that one."
[[ $own != *[[:space:]]* ]] || stop "The path of this folder must not contain spaces."
case $own in /mnt/* | /run/* | /var/log/* | /var/tmp/*)
    stop "Fedora cannot start from $own. Clone the repository into your home folder." ;;
esac
[ "$(realpath -m "$shared")" = "$shared" ] || stop "$shared must not be behind a link."
case $# in 0) ;; 1) [ "$1" = --remove ] ;; *) false ;; esac || stop "usage: $0 [--remove]"
[ $# = 1 ] || check_computer
mkdir -p "$shared"
exec 9< "$shared"
flock --nonblock 9 || stop "This script is already running."
locked=yes

if [ $# = 1 ]; then
    rm -rf "$shared"
    rmdir --ignore-fail-on-non-empty build
    echo "Removed $shared"
    exit
fi

echo "This script starts Fedora twice, in a VM without a window or network. You only watch."
echo "It uses a fake private disk. All its files are in $shared"
echo "It needs 8 GB of free disk space there at first, 4 GB later, and 2 GB of free memory."
echo "Ctrl-C stops everything at any moment."
copy_programs
get_template
build
if [ ! -e /sys/module/vhost_vsock ]; then
    module=(sudo modprobe vhost_vsock)
    ask_root "Root is needed to load the kernel module vhost_vsock, the connection between this
computer and Fedora. This is the only change outside $shared
The module stays loaded until the next restart of this computer." "${module[@]}"
    "${module[@]}"
fi
before=$(our_files)
started=yes

say "First start. It can take 2 minutes."
start_fedora "$own/start-1.log"
say "Fedora runs. It took its name and time zone from this computer:"
check_settings
[ "$found" = nothing ] || stop "The new disk was not empty."
echo "   Fedora wrote a file in /home with this text: $wrote"
kept=$wrote
say "Stopping Fedora."
stop_fedora || stop "Fedora did not stop cleanly."

say "Second start, with the same private disk."
start_fedora "$own/start-2.log"
check_settings
echo "   The file in /home: you see $found"
echo "                it should be $kept"
[ "$found" = "$kept" ] || stop "The file is not the same."
say "The file is still there. Stopping Fedora."
stop_fedora || stop "Fedora did not stop cleanly."
