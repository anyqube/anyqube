# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. Starts the network services of Qubes OS, which do not start by themselves, and
# reports what they did. All this must work without a network card.
until systemctl --quiet is-active multi-user.target; do sleep 0.2; done
units=(qubes-antispoof qubes-iptables qubes-network-uplink qubes-network qubes-firewall)
states() { systemctl is-active "${units[@]}" | xargs; }
ports() { ss --no-header --all --numeric --tcp --udp --raw | awk '{print $1, $5}' | sort; }
report="programs $(ip -V > /dev/null && ss -V > /dev/null && nft -v > /dev/null && echo run)"
report+=$'\n'"at boot: $(states)"
before=$(ports)
# Only a qube that gives network to others has these two. Without them the last two do not start.
touch /run/qubes-service/qubes-network /run/qubes-service/qubes-firewall
systemctl start "${units[@]}"
sleep 3 # a service that fails late, or opens a port late
report+=$'\n'"started: $(states)"
report+=$'\n'"restarts: $(systemctl show --property=NRestarts --value qubes-firewall)"
report+=$'\n'"tables: $(nft list tables | sort | xargs)"
report+=$'\n'"missing: $(journalctl --boot --output=cat "${units[@]/#/--unit=}" |
    grep -iE 'not found|no such file|cannot open|traceback' | xargs -d '\n')"
if [ -n "$before" ]; then report+=$'\n'"ports before: $(xargs <<< "$before")"; fi
report+=$'\n'"new ports: $(comm -13 <(echo "$before") <(ports) | xargs)"
report+=$'\n'"cards: $(ls /sys/class/net | xargs)"
report+=$'\n'"addresses: $(ip -oneline address | awk '{print $2, $4}' | xargs)"
report+=$'\n'"routes: $( (ip -4 route show table all && ip -6 route show table all || echo unknown) |
    grep -v ' dev lo ' | xargs)"
# The login service cuts off programs that opened the console before it. So open it each time.
while true; do
    printf '\n%s\n' "$(sed 's/^/ANYQUBE-NETWORK /; s/ *$/;/' <<< "$report")" > /dev/ttyS0
    sleep 1
done
