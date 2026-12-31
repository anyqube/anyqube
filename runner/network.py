# SPDX-License-Identifier: GPL-2.0-or-later
"""Gives a qube the internet, and nothing else, through passt. See docs/design.md."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import lockdown

OLDEST = 20260120  # an older passt may let UDP from outside in; see tests/passt
# Each qube is alone with its passt, so all can have the same addresses. They are those of
# Qubes OS, whose scripts expect the gateway at this MAC.
MAC, GATEWAY_MAC = "00:16:3e:5e:6c:00", "fe:ff:ff:ff:ff:ff"
ADDRESS, GATEWAY, DNS = "10.137.0.10", "10.137.0.1", "10.139.1.1"
SETTINGS = {"/qubes-mac": MAC, "/qubes-ip": ADDRESS, "/qubes-netmask": "255.255.255.255",
            "/qubes-gateway": GATEWAY, "/qubes-primary-dns": DNS,
            "/qubes-secondary-dns": DNS}  # passt forwards one address, and Fedora wants two
WATCHER = pathlib.Path(__file__).resolve().with_name("passt_watcher.py")
RESOLVER = "127.0.0.53"  # where Ubuntu's own resolver listens
RESOLVER_PORTS = "udp dport 53"  # TCP is refused: many connections switch its TCP port off
PRIVATE = ("0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, "
           "192.168.0.0/16, 224.0.0.0/3")


def find(cid):
    """The programs nft and passt."""
    programs = [shutil.which(name) for name in ("nft", "passt")]
    for name, program in zip(("nft", "passt"), programs):
        if not program:
            raise ValueError(f"{name} is not in PATH, and \"network\": true needs it")
    text = subprocess.run(
        [programs[1], "--version"], capture_output=True, text=True, errors="replace", timeout=10,
        stdin=subprocess.DEVNULL, check=False, preexec_fn=lockdown.apply_to_daemon,
        **lockdown.passt_identity(cid)).stdout
    # Ubuntu writes "passt 0.0~git20260120.386b5f5-1", passt itself "passt 2026_01_20.386b5f5".
    date = re.match(r"passt (?:0\.0~git)?(\d{4})_?(\d\d)_?(\d\d)\.", text)
    if not date or int("".join(date.groups())) < OLDEST:
        raise ValueError(f"passt must be of {OLDEST} or newer, but it is {text[:60]!r}")
    return programs


def rule(table, user):
    """One line, so nft sets all of it or nothing. It holds only for the user of this passt."""
    return (
        f"create table inet {table} {{ flags owner; "
        "chain refuse { meta l4proto tcp reject with tcp reset; reject; }; "
        f"chain qube {{ ip daddr {RESOLVER} {RESOLVER_PORTS} accept; "
        "meta nfproto != ipv4 goto refuse; "
        "fib daddr type { local, broadcast, multicast } goto refuse; "
        f"ip daddr {{ {PRIVATE} }} goto refuse; }}; "
        f"chain out {{ type filter hook output priority 0; meta skuid {user} jump qube; }}; }}\n")


class Connection:
    """The firewall rule and passt of one qube. The rule exists as long as the nft that owns it."""

    def __init__(self, spawn, programs, cid, card):
        """card is the socket whose other end is the network card in QEMU."""
        nft, passt = programs
        table, user = f"anyqube_{cid}", lockdown.FIRST_PASST + cid
        # With a home directory, nft would keep the rule in a history file there.
        self.owner = spawn([nft, "--interactive"], stdin=subprocess.PIPE,
                           stdout=subprocess.DEVNULL, env={"HOME": "/nonexistent"}, outlives=True)
        self.owner.stdin.write(rule(table, user).encode())
        self.owner.stdin.flush()
        self.wait_for_rule(nft, table, user)
        # What passt opens before the rule is there would stay open. So passt comes second.
        self.passt = spawn([
            passt, "--foreground", "--quiet", "--ipv4-only", "--fd", str(card.fileno()),
            "--address", ADDRESS, "--netmask", "32", "--gateway", GATEWAY,
            "--mac-addr", GATEWAY_MAC, "--no-map-gw", "--no-dhcp",
            "--no-dhcpv6", "--no-ndp", "--no-ra", "--search", "none",
            "--dns-forward", DNS, "--dns-host", RESOLVER,
            "--tcp-ports", "none", "--udp-ports", "none",
        ], (card.fileno(),), passt_of=cid, env={"PATH": os.environ.get("PATH", "")})
        # AppArmor takes away the signal with which the kernel would end passt after the runner.
        with open(os.pidfd_open(self.passt.pid), "rb", buffering=0) as passt_fd:
            fds = passt_fd.fileno(), self.owner.stdin.fileno()
            self.watcher = spawn([sys.executable, "-I", WATCHER, str(fds[0])],
                                 fds, stdin=subprocess.PIPE, outlives=True)
        self.ended = self.since = None
        self.watched = [os.pidfd_open(process.pid)
                        for process in (self.owner, self.passt, self.watcher)]

    def wait_for_rule(self, nft, table, user):
        """nft goes on after an error, so look at the rule itself."""
        end = time.monotonic() + 5
        while True:
            found = subprocess.run([nft, "--numeric", "list", "table", "inet", table], check=False,
                                   capture_output=True, text=True, timeout=10).stdout
            if "flags owner" in found and f"meta skuid {user} jump qube" in found:
                return
            if time.monotonic() > end or self.owner.poll() is not None:
                raise ValueError("the firewall rule for the network could not be set")
            time.sleep(0.05)

    def look(self):
        """If one of the three has ended, stop the others. Without the rule passt could reach
        everything, so this must be called as soon as one of watched is ready."""
        if self.ended:
            return
        for name, process in (("firewall rule", self.owner), ("passt", self.passt),
                              ("watcher", self.watcher)):
            if process.poll() is not None:
                self.ended, self.since = name, time.monotonic()
                self.passt.kill()
                self.passt.wait(5)
                self.watcher.kill()
                self.owner.kill()
                for file in self.watched:
                    os.close(file)
                self.watched = []
                return

    def news(self):
        """What to tell the owner, once. passt also ends when QEMU does, and that is no news.
        QEMU's own end follows at once then, so wait a second."""
        if self.since is None or time.monotonic() - self.since < 1:
            return None
        self.since = None
        return f"the qube runs on without network, because its {self.ended} ended"
