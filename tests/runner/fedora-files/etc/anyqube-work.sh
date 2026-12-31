# SPDX-License-Identifier: GPL-2.0-or-later
# Reports the file of the start before and writes a new one, on purpose without sync.
until systemctl --quiet is-active multi-user.target; do sleep 0.2; done
file=/home/user/anyqube-work
found=$(cat "$file" 2>/dev/null || echo nothing)
cat /proc/sys/kernel/random/boot_id > "$file"
modules=
for name in vmw_vsock_virtio_transport virtio_net snd_hda_intel; do
    modprobe "$name" && grep -q "^$name " /proc/modules || modules+="no-$name "
done
# These keep rare, risky protocols from loading. template/init.c copies them.
for rule in "/usr/lib/modules/$(uname -r)/etc/modprobe.d"/*; do
    [ "$(cat "$rule")" = "$(cat "/etc/modprobe.d/${rule##*/}" || echo missing)" ] ||
        modules+="no-${rule##*/} "
done
if touch /usr/lib/modules/test 2>/dev/null; then place=writable; else place=read-only; fi
zone=$(readlink /etc/localtime)
settings="$(qubesdb-read /name 2>&1) $(uname -n) ${zone#*/zoneinfo/} $(date +%z)"
for unit in anyqube-settings qubes-sysinit qubes-meminfo-writer; do
    settings+=" $(systemctl is-active $unit)"
done
# The login service cuts off programs that opened the console before it. So open it each time,
# and go on when a write fails.
while true; do
    printf '\nANYQUBE-SETTINGS %s\nANYQUBE-MODULES %s\nANYQUBE-WORK %s %s\n' "$settings" "${modules:-loaded }$place" "$found" "$(cat "$file")" > /dev/ttyS0
    sleep 1
done
