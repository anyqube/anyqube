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
if touch /usr/lib/modules/test 2>/dev/null; then place=writable; else place=read-only; fi
setting=$(timeout 20 qubesdb-read /name 2>&1)
# The login service cuts off programs that opened the console before it. So open it each time.
while printf '\nANYQUBE-NAME %s\nANYQUBE-MODULES %s\nANYQUBE-WORK %s %s\n' "$setting" "${modules:-loaded }$place" "$found" "$(cat "$file")" > /dev/ttyS0; do sleep 1; done
