# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Starts the network services of Qubes OS, which do not start by themselves, and
# reports what they did. All this must work without a network card.
until systemctl --quiet is-active multi-user.target; do sleep 0.2; done
units=(qubes-antispoof qubes-iptables qubes-network-uplink qubes-network qubes-firewall)
states() { systemctl is-active "${units[@]}" | xargs; }
ports() { ss --no-header --all --numeric --tcp --udp --raw | awk '{print $1, $5}' | sort; }
say() { echo "$1:${2:+ $2}"; }
ip -V && ss -V && nft -v && say programs run
say "at boot" "$(states)"
before=$(ports)
# Only a qube that gives network to others has these two. Without them the last two do not start.
touch /run/qubes-service/qubes-network /run/qubes-service/qubes-firewall
systemctl start "${units[@]}"
sleep 3 # a service that fails late, or opens a port late
say started "$(states)"
say restarts "$(systemctl show --property=NRestarts --value qubes-firewall)"
say tables "$(nft list tables | sort | xargs)"
say missing "$(journalctl --boot --output=cat "${units[@]/#/--unit=}" |
    grep -iE 'not found|no such file|cannot open|traceback' | xargs -d '\n')"
say "ports before" "$(xargs <<< "$before")"
say "new ports" "$(comm -13 <(echo "$before") <(ports) | xargs)"
say cards "$(ls /sys/class/net | xargs)"
say addresses "$(ip -oneline address | awk '{print $2, $4}' | xargs)"
say routes "$( (ip -4 route show table all && ip -6 route show table all || echo unknown) |
    grep -v ' dev lo ' | xargs)"
