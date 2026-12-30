#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs passt with one end of a socket pair instead of a VM. Started by run.sh, as root in
a private network, which plays the computer. passt itself gets no rights."""
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

COMPUTER, OTHER = "198.51.100.2", "198.51.100.1"  # OTHER is another computer
PORT = 8080
RESOLVER = "127.0.0.53"  # where Ubuntu's own resolver listens
GUEST, GATEWAY, GUEST_DNS = "10.99.0.2", "10.99.0.1", "10.99.0.3"
GUEST_MAC = bytes.fromhex("525400123456")
ANSWER = "203.0.113.7"
BANNER = b"hello from the computer"
TABLE = "anyqube_passt"
INTERNET, EVERYONE, MDNS = "203.0.113.9", "255.255.255.255", "224.0.0.251"
MDNS_PORT = 5353
QUIET = 20  # seconds; passt closes an unused UDP port after 180
accepted = []


def fail(text):
    sys.exit(f"FAIL: {text}")


def check(good, text):
    if not good:
        fail(text)
    print(f"ok: {text}", flush=True)


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=10).stdout


def guard(outside):
    """Nothing below may touch the network or firewall of the computer itself."""
    if os.stat("/proc/self/ns/net").st_ino == int(outside):
        fail("this is not a private network")
    if [name for _, name in socket.if_nameindex()] != ["lo"]:
        fail("this network is already in use")


def serve_tcp(server):
    while True:
        client, address = server.accept()
        accepted.append(address)
        client.sendall(BANNER)
        client.close()


def serve_dns(server):
    while True:
        query, address = server.recvfrom(512)
        # Same ID and question, one A record that points at the name in the question.
        server.sendto(query[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0) + query[12:]
                      + struct.pack("!HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton(ANSWER), address)


def inside(other):
    return ["nsenter", f"--target={other.pid}", "--net"]


def make_computer():
    """Returns the process that holds the network of the other computer."""
    other = subprocess.Popen(["unshare", "--net", "sleep", "infinity"])
    end = time.monotonic() + 5
    while os.stat(f"/proc/{other.pid}/ns/net").st_ino == os.stat("/proc/self/ns/net").st_ino:
        if time.monotonic() > end:
            fail("no network for the other computer")
        time.sleep(0.01)
    run("ip", "link", "set", "lo", "up")
    run("ip", "link", "add", "out0", "type", "veth", "peer", "name", "out1")
    run("ip", "address", "add", f"{COMPUTER}/24", "dev", "out0")
    run("ip", "link", "set", "out0", "up")
    run("ip", "link", "set", "out1", "netns", str(other.pid))
    run(*inside(other), "ip", "address", "add", f"{OTHER}/24", "dev", "out1")
    run(*inside(other), "ip", "link", "set", "out1", "up")
    run("ip", "route", "add", "default", "via", OTHER)
    # passt forwards DNS to the resolver in resolv.conf.
    with tempfile.NamedTemporaryFile("w") as file:
        file.write(f"nameserver {RESOLVER}\n")
        file.flush()
        os.chmod(file.name, 0o644)
        run("mount", "--bind", file.name, "/etc/resolv.conf")  # seen only in here
    tcp = socket.create_server((COMPUTER, PORT))
    dns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dns.bind((RESOLVER, 53))
    threading.Thread(target=serve_tcp, args=(tcp,), daemon=True).start()
    threading.Thread(target=serve_dns, args=(dns,), daemon=True).start()
    return other


def checksum(data):
    data += b"\0" * (len(data) % 2)
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


class Guest:
    """The VM's side of the socket pair: a length of 4 bytes, then an Ethernet frame."""

    def __init__(self, sock):
        self.sock, self.mac, self.port = sock, b"\xff" * 6, 40000

    def send(self, kind, payload):
        frame = self.mac + GUEST_MAC + struct.pack("!H", kind) + payload
        self.sock.sendall(struct.pack("!I", len(frame)) + frame)

    def send_ip(self, protocol, target, payload):
        ends = socket.inet_aton(GUEST) + socket.inet_aton(target)
        if protocol == socket.IPPROTO_TCP:
            total = checksum(ends + struct.pack("!HH", protocol, len(payload)) + payload)
            payload = payload[:16] + struct.pack("!H", total) + payload[18:]
        head = struct.pack("!BBHHHBBH", 0x45, 0, 20 + len(payload), 1, 0, 64, protocol, 0) + ends
        self.send(0x0800, head[:10] + struct.pack("!H", checksum(head)) + head[12:] + payload)

    def exactly(self, count):
        data = b""
        while len(data) < count:
            try:
                part = self.sock.recv(count - len(data))
            except ConnectionResetError:
                part = b""
            if not part:
                fail("passt closed the socket")
            data += part
        return data

    def receive(self, match, what):
        """The first result of match(kind, payload) that is not None, within 5 seconds."""
        end = time.monotonic() + 5
        while (left := end - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                frame = self.exactly(struct.unpack("!I", self.exactly(4))[0])
            except TimeoutError:
                break
            found = match(int.from_bytes(frame[12:14], "big"), frame[14:])
            if found is not None:
                return found
        fail(f"no answer: {what}")

    def receive_ip(self, protocol, source, port, what):
        def match(kind, packet):
            if kind != 0x0800 or packet[9] != protocol or packet[12:16] != socket.inet_aton(source):
                return None
            data = packet[(packet[0] & 15) * 4:int.from_bytes(packet[2:4], "big")]
            return data if int.from_bytes(data[2:4], "big") == port else None
        return self.receive(match, what)

    def arp(self):
        ask = struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1) + GUEST_MAC + socket.inet_aton(GUEST)
        self.send(0x0806, ask + b"\0" * 6 + socket.inet_aton(GATEWAY))
        # passt may ask for our address first, so wait for a reply (2) about the gateway.
        reply = self.receive(lambda kind, data: data if kind == 0x0806 and data[6:8] == b"\0\2"
                             and data[14:18] == socket.inet_aton(GATEWAY) else None, "ARP")
        self.mac = reply[8:14]
        return reply[18:24] == GUEST_MAC

    def dns(self):
        self.port += 1
        query = struct.pack("!6H", self.port, 0x0100, 1, 0, 0, 0) + b"\4test\7example\0\0\1\0\1"
        self.send_ip(socket.IPPROTO_UDP, GUEST_DNS,
                     struct.pack("!4H", self.port, 53, 8 + len(query), 0) + query)
        reply = self.receive_ip(socket.IPPROTO_UDP, GUEST_DNS, self.port, "DNS")[8:]
        return reply[:2] == query[:2] and reply[-4:] == socket.inet_aton(ANSWER)

    def send_udp(self, port, target, target_port):
        self.send_ip(socket.IPPROTO_UDP, target, struct.pack("!4H", port, target_port, 12, 0) + b"ping")

    def reached_by(self, other, port):
        """Sends UDP to this port from outside. Returns the senders that reach the qube side."""
        senders = {"another computer": (inside(other), COMPUTER), "a program here": ([], "127.0.0.1")}
        code = "import socket, sys; socket.socket(2, 2).sendto(sys.argv[1].encode(), (sys.argv[2], int(sys.argv[3])))"
        for name, (prefix, target) in senders.items():
            run(*prefix, "python3", "-I", "-c", code, name, target, str(port))
        reached, end = set(), time.monotonic() + 1
        while (left := end - time.monotonic()) > 0 and select.select([self.sock], [], [], left)[0]:
            frame = self.exactly(struct.unpack("!I", self.exactly(4))[0])
            reached |= {name for name in senders if frame.endswith(name.encode())}
        return sorted(reached)

    def connect(self):
        """What the computer sent, or None if it refused."""
        self.port += 1

        def segment(flags, sequence, acknowledge):
            self.send_ip(socket.IPPROTO_TCP, COMPUTER, struct.pack(
                "!HHIIBBHHH", self.port, PORT, sequence, acknowledge, 5 << 4, flags, 65535, 0, 0))

        def answer():
            data = self.receive_ip(socket.IPPROTO_TCP, COMPUTER, self.port, "TCP")
            return data[13], int.from_bytes(data[4:8], "big"), data[(data[12] >> 4) * 4:]
        segment(0x02, 1000, 0)  # SYN
        flags, sequence, _ = answer()
        if flags & 0x04:  # RST
            return None
        if flags & 0x12 != 0x12:
            fail(f"unexpected TCP flags {flags:#x}")
        segment(0x10, 1001, sequence + 1)  # ACK
        data = b""
        while not data:
            flags, _, data = answer()
            if flags & 0x04:
                fail("the connection broke")
        segment(0x04, 1001, 0)  # RST, so that nothing is sent again
        return data


def limited(user, *command):
    return ["setpriv", f"--reuid={user}", f"--regid={user}", "--clear-groups", "--inh-caps=-all",
            "--ambient-caps=-all", "--bounding-set=-all", "--no-new-privs", *command]


def has_no_rights(status, user, own_namespace=False):
    """The kernel fills the bounding set again in a new user namespace. It counts only there,
    and no_new_privs and passt's own seccomp filter keep it from being used."""
    fields = dict(line.split(":", 1) for line in status.splitlines())
    print("   ", {name: fields[name].split() for name in (
        "Uid", "Gid", "Groups", "CapPrm", "CapEff", "CapBnd", "NoNewPrivs", "Seccomp")})
    return (fields["Uid"].split() == fields["Gid"].split() == [user] * 4
            and not fields["Groups"].split() and fields["NoNewPrivs"].strip() == "1"
            and (fields["Seccomp"].strip() == "2" if own_namespace else not int(fields["CapBnd"], 16))
            and not any(int(fields[f"Cap{name}"], 16) for name in ("Inh", "Prm", "Eff", "Amb")))


def start_passt(user):
    check(has_no_rights(run(*limited(user, "cat", "/proc/self/status")), user),
          "a program started like passt has no rights and cannot gain any")
    ours, theirs = socket.socketpair()
    passt = subprocess.Popen(limited(
        user, "/usr/bin/passt", "--foreground", "--stderr", "--ipv4-only", "--fd", str(theirs.fileno()),
        "--address", GUEST, "--netmask", "24", "--gateway", GATEWAY, "--no-map-gw",
        "--search", "none", "--dns-forward", GUEST_DNS), pass_fds=[theirs.fileno()])
    theirs.close()
    guest = Guest(ours)
    check(guest.arp(), "passt starts and answers an ARP request")
    process = Path(f"/proc/{passt.pid}")
    try:
        profile = (process / "attr/apparmor/current").read_text().strip("\0\n")
        check(profile == "passt (enforce)", f"AppArmor limits passt, profile: {profile}")
    except OSError:
        print("    no AppArmor here")
    check((process / "comm").read_text().startswith("passt")
          and has_no_rights((process / "status").read_text(), user, True), "the running passt has no rights")
    return passt, guest


def start_owner(user):
    """The rule lives as long as this nft. It allows passt the resolver, and nothing else here."""
    owner = subprocess.Popen(["nft", "--interactive"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, text=True)
    local = f"meta skuid {user} fib daddr type local"
    owner.stdin.write(
        f"table inet {TABLE} {{ flags owner; chain out {{ type filter hook output priority 0; "
        f"meta skuid {user} ip daddr {RESOLVER} udp dport 53 accept; "
        f"{local} meta l4proto tcp reject with tcp reset; {local} reject; }}; }}\n")
    owner.stdin.flush()
    end = time.monotonic() + 5
    # nft goes on after an error, so look at the rule itself.
    while f"skuid {user}" not in run("nft", "list", "ruleset"):
        if time.monotonic() > end or owner.poll() is not None:
            fail("the rule was not set")
        time.sleep(0.05)
    return owner


def stop_with(owner, passt, noticed):
    """Stops passt as soon as the owner of the rule is gone."""
    watched = select.poll()
    watched.register(os.pidfd_open(owner.pid), select.POLLIN)

    def watch():
        watched.poll()
        noticed.append(time.monotonic())
        passt.kill()
    threading.Thread(target=watch, daemon=True).start()


def udp_ports(user):
    rows = [line.split() for line in Path("/proc/net/udp").read_text().splitlines()[1:]]
    return {int(row[1].split(":")[1], 16) for row in rows if row[7] == user}


def check_udp(guest, other, user):
    """A UDP port that the qube side has used must not let anyone else in."""
    def closed(when):
        for port, use in ports.items():
            if reached := guest.reached_by(other, port):
                fail(f"UDP from {' and '.join(reached)} reached the qube side {when}, on a port used for {use}")
            print(f"ok: UDP from outside does not reach the qube side {when}, on a port used for {use}", flush=True)
    check(guest.dns(), "passt answers a DNS question before the UDP check")
    ports = {guest.port: "DNS", 5001: f"a packet to {EVERYONE}"}
    guest.send_udp(5001, EVERYONE, 9)
    closed("at once")
    time.sleep(QUIET)
    check(guest.port in udp_ports(user), f"passt still has the DNS port open after {QUIET} quiet seconds")
    closed(f"after {QUIET} quiet seconds")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as program:
        program.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        program.bind(("", MDNS_PORT))
        guest.send_udp(MDNS_PORT, INTERNET, 9)
        guest.send_udp(MDNS_PORT, MDNS, MDNS_PORT)
        time.sleep(0.5)
        check(MDNS_PORT in udp_ports(user), f"passt shares UDP port {MDNS_PORT} with a program here")
        check(not guest.reached_by(other, MDNS_PORT), "the qube side gets no packets of that program")
        program.settimeout(1)
        got = {program.recv(100).decode() for _ in range(2)}
        check(got == {"another computer", "a program here"}, "the program still gets all its packets")
    check(guest.dns(), "after all this, passt still answers a DNS question")


def refused(guest):
    count = len(accepted)
    return guest.connect() is None and len(accepted) == count


def main():
    outside, user = sys.argv[1:]
    guard(outside)
    other = make_computer()
    passt, guest = start_passt(user)
    check(guest.dns(), "passt answers a DNS question")
    check(guest.connect() == BANNER, "without the rule, a connection to the computer works")

    owner = start_owner(user)
    noticed = []
    stop_with(owner, passt, noticed)
    check(refused(guest), "with the rule, a connection to the computer is refused")
    check(guest.dns(), "with the rule, passt still answers a DNS question")
    with socket.create_connection((COMPUTER, PORT), timeout=5) as client:
        check(client.recv(100) == BANNER, "with the rule, other users still reach the computer")

    run("nft", "add", "table", "inet", "decoy")
    run("nft", "flush", "ruleset")
    check("decoy" not in run("nft", "list", "tables"), "nft flush ruleset removes an ordinary table")
    check(refused(guest), "after nft flush ruleset, the connection is still refused")
    check(guest.dns(), "after nft flush ruleset, passt still answers a DNS question")

    check_udp(guest, other, user)

    check(passt.poll() is None and not noticed, "passt runs while the rule has an owner")
    killed = time.monotonic()
    owner.kill()
    passt.wait(timeout=5)
    ended = time.monotonic()
    owner.wait(timeout=5)
    check(noticed and noticed[0] >= killed, "the test notices that the owner was killed, and stops passt")
    check(TABLE not in run("nft", "list", "tables"), "the rule is gone with its owner")
    print(f"    passt outlived the kill of the owner by up to {(ended - killed) * 1000:.1f} ms")

    other.kill()
    other.wait(timeout=5)
    left = [entry for entry in os.listdir("/proc") if entry.isdigit() and int(entry) != os.getpid()]
    check(not left, "no process is left in the private network")


if __name__ == "__main__":
    main()
