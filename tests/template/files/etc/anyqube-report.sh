#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Waits for the end of the boot, reports, and turns the VM off.
state=$(timeout 400 systemctl is-system-running --wait)
# A timer starts this 10 seconds after power-on. Wait for it, so that it is always listed.
systemctl start qubes-sync-time.service
# Not earlier: the login service resets the console, which cuts off older writers.
exec > /dev/ttyS0 2>&1
dmesg --console-off
echo
echo "ANYQUBE-STATE $state"
for unit in multi-user.target emergency.target rescue.target; do
    echo "ANYQUBE-TARGET $unit $(systemctl is-active "$unit")"
done
systemctl list-units --state=failed --plain --no-legend | sed 's/^\([^ ]*\).*/ANYQUBE-FAILED \1/'
# A unit that never started because something it needs is missing does not count as failed.
# Only the messages of systemd name it.
journalctl --sync
journalctl --boot --identifier=systemd --output=cat |
    sed -n 's/^\(Dependency failed for\|Timed out waiting for device\) \([^ ]*\).*/\2/p' |
    sed 's/\.$//' | sort -u | sed 's/^/ANYQUBE-NOT-STARTED /'
systemctl list-jobs --plain --no-legend | sed 's/^/ANYQUBE-JOB /'
echo "ANYQUBE-SWAP $(swapon --noheadings --show=SIZE)"
echo "ANYQUBE-RNG $(cat /sys/class/misc/hw_random/rng_current)"
echo "ANYQUBE-SELINUX $(getenforce)"
serial() { cat "/sys/block/$(basename "$(readlink -f "$1")")/serial"; } # DEVICE
for dir in /rw /home /usr/local; do
    echo "ANYQUBE-MOUNT $dir $(serial "$(findmnt --noheadings --nofsroot --output SOURCE "$dir")")"
done
# These lines differ between boots, so they are not in the expected report.
udevadm settle
for disk in /dev/nvme?n? /dev/sd?; do
    [ -b "$disk" ] || continue
    links=$(udevadm info --query=symlink "$disk" | grep -ow 'xvd[a-z0-9]*' | tr '\n' ' ')
    echo "ANYQUBE-OTHER-DISK $disk" \
        "$(udevadm info --query=property --property=ID_SERIAL_SHORT --value "$disk") ${links:-no name of ours}"
done
echo "ANYQUBE-PRIVATE-NAME $(readlink -f /dev/xvdb)"
file=/home/user/anyqube-test
if [ -e "$file" ]; then found=old; else found=new; cat /proc/sys/kernel/random/boot_id > "$file"; fi
echo "ANYQUBE-HOME $found $(cat "$file")"
[ ! -e /etc/anyqube-change ] || echo "ANYQUBE-ETC old change found"
echo changed > /etc/anyqube-change && sync && echo "ANYQUBE-ETC $(cat /etc/anyqube-change)"
echo "ANYQUBE-BOOT END"
systemctl poweroff
