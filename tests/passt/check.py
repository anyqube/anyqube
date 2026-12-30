#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs passt with one end of a socket pair instead of a VM. Started by run.sh, as root in
a private network, which plays the computer. passt itself gets no rights.

passt runs twice. The first time without the rule and with an open port, so that every check
has to notice something. The second time as in real use, where they must notice nothing."""
import contextlib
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
HOME = ["10.1.1.1", "100.64.1.1", "169.254.1.1", "172.16.1.1", "192.168.1.1"]  # not the internet
PRIVATE = ("0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, "
           "192.168.0.0/16, 224.0.0.0/3")
MDNS_PORT, OPEN_PORT = 5353, 7000
LISTENS = "0A"  # in /proc/net/tcp
QUIET = 20  # seconds; passt closes an unused UDP port after 180
accepted, heard = [], set()
TCP, UDP = socket.SOCK_STREAM, socket.SOCK_DGRAM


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


def serve(function, server):
    def forever():
        while True:
            function(server)
    threading.Thread(target=forever, daemon=True).start()


def answer_tcp(server):
    client, address = server.accept()
    accepted.append(address)
    client.sendall(BANNER)
    client.close()


def answer_dns(server):
    query, address = server.recvfrom(512)
    # Same ID and question, one A record that points at the name in the question.
    server.sendto(query[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0) + query[12:]
                  + struct.pack("!HHHIH", 0xC00C, 1, 1, 60, 4) + socket.inet_aton(ANSWER), address)


def hear_udp(server):
    heard.add(server.recv(100).decode())


@contextlib.contextmanager
def network(pid):
    """Sockets made in here belong to the network of that process."""
    home, there = (os.open(f"/proc/{name}/ns/net", os.O_RDONLY) for name in ("self", pid))
    os.setns(there, os.CLONE_NEWNET)
    try:
        yield
    finally:
        os.setns(home, os.CLONE_NEWNET)
        os.close(home)
        os.close(there)


def bind_udp(address, port):
    server = socket.socket(socket.AF_INET, UDP)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((address, port))
    return server


def listen():
    """A TCP and a UDP server on every address of this network."""
    serve(hear_udp, bind_udp("", PORT))
    serve(answer_tcp, socket.create_server(("", PORT)))


def make_computer():
    """Returns the process that holds the network of the other computer."""
    other = subprocess.Popen(["sleep", "infinity"], preexec_fn=lambda: os.unshare(os.CLONE_NEWNET))
    run("ip", "link", "set", "lo", "up")
    run("ip", "link", "add", "out0", "type", "veth", "peer", "name", "out1")
    run("ip", "address", "add", f"{COMPUTER}/24", "dev", "out0")
    run("ip", "link", "set", "out0", "up")
    run("ip", "link", "set", "out1", "netns", str(other.pid))
    with network(other.pid):
        run("ip", "address", "add", f"{OTHER}/24", "dev", "out1")
        for address in [INTERNET, *HOME]:
            run("ip", "address", "add", address, "dev", "lo")
        for device in "lo", "out1":
            run("ip", "link", "set", device, "up")
        listen()
    run("ip", "route", "add", "default", "via", OTHER)
    # passt forwards DNS to the resolver in resolv.conf.
    with tempfile.NamedTemporaryFile("w") as file:
        file.write(f"nameserver {RESOLVER}\n")
        file.flush()
        os.chmod(file.name, 0o644)
        run("mount", "--bind", file.name, "/etc/resolv.conf")  # seen only in here
    listen()
    serve(answer_dns, bind_udp(RESOLVER, 53))
    mdns = bind_udp("", MDNS_PORT)
    mdns.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    socket.inet_aton(MDNS) + socket.inet_aton(COMPUTER))
    serve(hear_udp, mdns)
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

    def send_udp(self, port, target, target_port, text=b"ping"):
        self.send_ip(socket.IPPROTO_UDP, target, struct.pack("!4H", port, target_port, 8 + len(text), 0) + text)

    def udp_reaches(self, targets):
        """The addresses where a UDP packet of the qube side arrives at a program."""
        texts = {}
        heard.clear()  # the first passt used the same ports
        for target in targets:
            self.port += 1
            texts[target] = f"{target} from {self.port}"
            self.send_udp(self.port, target, MDNS_PORT if target == MDNS else PORT, texts[target].encode())
        time.sleep(1)
        return [target for target in targets if texts[target] in heard]

    def gets(self, kind, port, sender, text):
        """Whether this packet arrives. passt may add zeros at the end of a frame."""
        end = time.monotonic() + 0.5
        while (left := end - time.monotonic()) > 0 and select.select([self.sock], [], [], left)[0]:
            packet = self.exactly(struct.unpack("!I", self.exactly(4))[0])[14:]
            data = packet[(packet[0] & 15) * 4:int.from_bytes(packet[2:4], "big")]
            if data[:4] == struct.pack("!HH", sender, port):
                if (packet[9], data[8:]) == (socket.IPPROTO_UDP, text) and kind == UDP:
                    return True
                if packet[9] == socket.IPPROTO_TCP and data[13] & 0x12 == 0x02 and kind == TCP:
                    return True
        return False

    def reached_by(self, other, kind, port):
        """Who can reach the qube side through this port of the computer."""
        reached = []
        for name, pid, target in ("another computer", other.pid, COMPUTER), ("a program here", "self", "127.0.0.1"):
            with network(pid), socket.socket(socket.AF_INET, kind) as sender:
                sender.settimeout(1)
                with contextlib.suppress(OSError):  # refused
                    sender.connect((target, port))
                    sender.send(name.encode())
                if self.gets(kind, port, sender.getsockname()[1], name.encode()):
                    reached.append(name)
        return reached

    def connect(self, target, close=True):
        """What the server there sent, or None if the connection was refused."""
        self.port += 1

        def segment(flags, sequence, acknowledge):
            self.send_ip(socket.IPPROTO_TCP, target, struct.pack(
                "!HHIIBBHHH", self.port, PORT, sequence, acknowledge, 5 << 4, flags, 65535, 0, 0))

        def answer():
            data = self.receive_ip(socket.IPPROTO_TCP, target, self.port, "TCP")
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
        if close:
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


def start_passt(user, *open_ports):
    """In real use, the rule has to be there first: what is opened before it stays open."""
    if not open_ports:
        check(f"skuid {user}" in run("nft", "list", "ruleset"), "the rule is there before passt starts")
    check(has_no_rights(run(*limited(user, "cat", "/proc/self/status")), user),
          "a program started like passt has no rights and cannot gain any")
    ours, theirs = socket.socketpair()
    passt = subprocess.Popen(limited(
        user, "/usr/bin/passt", "--foreground", "--stderr", "--ipv4-only", "--fd", str(theirs.fileno()),
        "--address", GUEST, "--netmask", "24", "--gateway", GATEWAY, "--no-map-gw",
        "--search", "none", "--dns-forward", GUEST_DNS, *open_ports), pass_fds=[theirs.fileno()])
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
    """The rule lives as long as this nft. It allows passt the resolver and the internet."""
    owner = subprocess.Popen(["nft", "--interactive"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, text=True)
    owner.stdin.write(
        f"table inet {TABLE} {{ flags owner; "
        "chain refuse { meta l4proto tcp reject with tcp reset; reject; }; "
        f"chain qube {{ ip daddr {RESOLVER} udp dport 53 accept; "
        "fib daddr type { local, broadcast, multicast } goto refuse; "
        f"ip daddr {{ {PRIVATE} }} goto refuse; }}; "
        f"chain out {{ type filter hook output priority 0; meta skuid {user} jump qube; }}; }}\n")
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


def ports(user, kind, state=""):
    """The ports of the computer that passt has open."""
    rows = [line.split() for line in Path(f"/proc/net/{kind}").read_text().splitlines()[1:]]
    return {int(row[1].split(":")[1], 16) for row in rows if row[7] == user and row[3].startswith(state)}


def check_can_fail(guest, other, user):
    """Without the rule and with an open port, each check below has to notice something."""
    everywhere = [COMPUTER, *HOME, MDNS, INTERNET]
    check(guest.udp_reaches(everywhere) == everywhere, f"without the rule, UDP reaches {', '.join(everywhere)}")
    for target in [COMPUTER, *HOME, INTERNET]:
        check(guest.connect(target) == BANNER, f"without the rule, a connection to {target} works")
    everyone = ["another computer", "a program here"]
    check(guest.reached_by(other, UDP, OPEN_PORT) == everyone, "the test notices UDP from outside on an open port")
    check(guest.reached_by(other, TCP, OPEN_PORT) == everyone, "the test notices TCP from outside on an open port")
    check(OPEN_PORT in ports(user, "tcp", LISTENS), "the test notices that passt listens on a TCP port")


def check_rule(guest, when):
    refused = [COMPUTER, *HOME]
    reached = guest.udp_reaches([*refused, MDNS, INTERNET])
    check(reached == [INTERNET], f"{when}, UDP reaches only the internet, reached: {', '.join(reached)}")
    count = len(accepted)
    for target in refused:
        check(guest.connect(target) is None, f"{when}, a connection to {target} is refused")
    check(len(accepted) == count, f"{when}, no server saw a refused connection")
    check(guest.connect(INTERNET) == BANNER, f"{when}, a connection to the internet works")
    check(guest.dns(), f"{when}, passt answers a DNS question")


def check_outside(guest, other, user):
    """A port that the qube side has used must not let anyone else in."""
    def closed(when):
        for port, use in used.items():
            if reached := guest.reached_by(other, UDP, port):
                fail(f"UDP from {' and '.join(reached)} reached the qube side {when}, on a port used for {use}")
            state = "open" if port in ports(user, "udp") else "not open"
            print(f"ok: UDP from outside does not reach the qube side {when}, on a port used for {use}, "
                  f"which is {state}", flush=True)
    check(guest.dns(), "passt answers a DNS question before the check from outside")
    # The passt of Ubuntu 26.04 does not keep the second port open, the one of 24.04 does.
    used = {guest.port: "DNS", 5001: f"a packet to {EVERYONE}"}
    guest.send_udp(5001, EVERYONE, 9)
    closed("at once")
    time.sleep(QUIET)
    check(guest.port in ports(user, "udp"), f"passt still has the DNS port open after {QUIET} quiet seconds")
    closed(f"after {QUIET} quiet seconds")

    guest.send_udp(MDNS_PORT, INTERNET, PORT)
    time.sleep(0.5)
    check(MDNS_PORT in ports(user, "udp"), f"passt shares UDP port {MDNS_PORT} with a program here")
    heard.clear()
    check(not guest.reached_by(other, UDP, MDNS_PORT), "the qube side gets no packets of that program")
    check(heard == {"another computer", "a program here"}, "the program still gets all its packets")

    check(guest.connect(INTERNET, close=False) == BANNER and ports(user, "tcp"),
          "a connection of the qube side is open")
    for port in ports(user, "tcp"):
        check(not guest.reached_by(other, TCP, port), "TCP from outside does not reach the qube side on its port")
    check(not ports(user, "tcp", LISTENS), "passt listens on no TCP port")
    check(guest.dns(), "after all this, passt still answers a DNS question")


def main():
    outside, user = sys.argv[1:]
    guard(outside)
    other = make_computer()
    passt, guest = start_passt(user, "--tcp-ports", str(OPEN_PORT), "--udp-ports", str(OPEN_PORT))
    check_can_fail(guest, other, user)
    passt.kill()
    passt.wait(timeout=5)

    owner = start_owner(user)
    passt, guest = start_passt(user)
    noticed = []
    stop_with(owner, passt, noticed)
    check_rule(guest, "with the rule")
    with socket.create_connection((COMPUTER, PORT), timeout=5) as client:
        check(client.recv(100) == BANNER, "with the rule, other users still reach the computer")
    run("nft", "add", "table", "inet", "decoy")
    run("nft", "flush", "ruleset")
    check("decoy" not in run("nft", "list", "tables"), "nft flush ruleset removes an ordinary table")
    check_rule(guest, "after nft flush ruleset")
    check_outside(guest, other, user)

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
