# SPDX-License-Identifier: GPL-2.0-or-later
# Reports the file of the start before and writes a new one, on purpose without sync.
until systemctl --quiet is-active multi-user.target; do sleep 0.2; done
file=/home/user/anyqube-work
found=$(cat "$file" 2>/dev/null || echo nothing)
cat /proc/sys/kernel/random/boot_id > "$file"
# The login service cuts off programs that opened the console before it. So open it each time.
while printf '\nANYQUBE-WORK %s %s\n' "$found" "$(cat "$file")" > /dev/ttyS0; do sleep 1; done
