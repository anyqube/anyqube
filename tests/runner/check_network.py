# SPDX-License-Identifier: GPL-2.0-or-later
"""Fedora in a qube with network, in front of the made-up internet of tests/passt/check.py. Called
by check_disks.py. Everything happens in a private network with a firewall of its own.

A third qube, open, has no protection on purpose, so that every check has to notice something."""
import base64
import importlib.util
import os
import pathlib
import shlex
import signal
import socket
import subprocess
import termios
import time

import lockdown
import network

spec = importlib.util.spec_from_file_location("internet", "tests/passt/check.py")
internet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(internet)

INTERNET6, COMPUTER6 = "2001:db8::1", "2001:db8::2"
REFUSED = [internet.COMPUTER, *internet.HOME, network.GATEWAY]
OPEN = str(internet.OPEN_PORT)
SECRET = "from outside"
arrived = []  # TCP connections to Ubuntu's own resolver

# Arguments: a name, then ADDRESS,PORT. Prints what TCP gave. The servers note what UDP brought.
PROBE = """import socket, sys
for word in sys.argv[2:]:
    target, port = word.split(",")
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as udp, socket.socket(family) as tcp:
        tcp.settimeout(5)
        found = "nothing"
        try:
            udp.sendto(f"{sys.argv[1]} {target}".encode(), (target, int(port)))
            tcp.connect((target, int(port)))
            found = tcp.recv(100).decode()
        except OSError as error:
            found = type(error).__name__
        print(target, port, found, sep="|")
"""
# Prints every packet on the card that someone outside sent unasked. Needs root.
LISTEN = """import socket
card = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
print("started", flush=True)
while True:
    packet = card.recv(65535)
    if packet[12:14] == bytes([8, 0]) and packet[26:30] != socket.inet_aton("ADDRESS"):
        if packet[23] == 17 and b"from outside" in packet:
            print("UDP", flush=True)
        if packet[23] == 6 and packet[47] & 0x12 == 2:
            print("TCP", flush=True)
""".replace("ADDRESS", network.ADDRESS)
PAGE = """import urllib.request
print(urllib.request.urlopen("http://test.example/", timeout=20).read().decode())"""


def python(code, *words):
    text = base64.b64encode(code.encode()).decode()
    return f'python3 -c "$(echo {text} | base64 -d)" ' + shlex.join(words)


def answer_page(server):
    client, _ = server.accept()
    client.recv(4096)
    client.sendall(b"HTTP/1.0 200 OK\r\n\r\na page of the internet")
    client.close()


def answer_resolver(server):
    client, address = server.accept()
    arrived.append(address)
    client.sendall(internet.BANNER)
    client.close()


def listen6():
    udp = socket.socket(socket.AF_INET6, internet.UDP)
    udp.bind((INTERNET6, internet.PORT))
    internet.serve(internet.hear_udp, udp)
    internet.serve(internet.answer_tcp, socket.create_server(
        (INTERNET6, internet.PORT), family=socket.AF_INET6))


def make_internet():
    internet.guard(0)
    resolv = pathlib.Path(os.path.realpath("/etc/resolv.conf"))  # in /run, which is new here
    resolv.parent.mkdir(parents=True, exist_ok=True)
    resolv.touch()
    other = internet.make_computer()
    internet.run("ip", "address", "add", f"{COMPUTER6}/64", "dev", "out0", "nodad")
    with internet.network(other.pid):
        internet.run("ip", "address", "add", internet.ANSWER, "dev", "lo")
        internet.run("ip", "address", "add", f"{INTERNET6}/64", "dev", "out1", "nodad")
        listen6()
        internet.serve(answer_page, socket.create_server((internet.ANSWER, 80)))
    internet.serve(answer_resolver, socket.create_server((internet.RESOLVER, 53)))
    return other


def users():
    """The user numbers of all running passt."""
    found = set()
    for folder in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            status = (folder / "status").read_text(errors="replace")
            user = int(status.split("\nUid:")[1].split()[0])
            if user >= lockdown.FIRST_PASST and "\nState:\tZ" not in status:
                found.add(user)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return found


def tables():
    return internet.run("nft", "list", "tables").split("\n")[:-1]


def child(qube, program):
    """The process ID of this program of a qube."""
    listed = internet.run("ps", "-ww", "-o", "pid=,args=", "--ppid", str(qube.runner.pid))
    return next(int(line.split()[0]) for line in listed.splitlines()
                if program in line.split()[1])


def run(disks):
    """disks is the module check_disks, whose helpers this uses."""
    check, wait_for, command, Qube = disks.check, disks.wait_for, disks.command, disks.Qube
    disks.use_template()
    other = make_internet()

    def probe(qube, *targets):
        """Which of ADDRESS,PORT the qube reached by UDP, and which by TCP."""
        internet.heard.clear()
        code, output, error = command(qube.name, python(PROBE, qube.name, *targets))
        check(f"{qube.name} tried {len(targets)} addresses {error[-200:]}", code == 0)
        time.sleep(1)
        tcp = [line.rsplit("|", 1)[0].replace("|", ",") for line in output.decode().splitlines()
               if line.endswith(internet.BANNER.decode())]
        return [target for target in targets
                if f"{qube.name} {target.split(',')[0]}" in internet.heard], tcp

    def addresses(*more):
        return [f"{target},{internet.PORT}" for target in (*REFUSED[:-1], *more)]
    mdns, inside = f"{internet.MDNS},{internet.MDNS_PORT}", f"{internet.INTERNET},{internet.PORT}"
    dns = f"{network.DNS},53"

    def check_refused(qube, when):
        found = probe(qube, *addresses(network.GATEWAY), mdns, inside)
        check(f"{qube.name}, {when}: UDP and TCP reach only the internet: {found}",
              found == ([inside], [inside]))
        before = len(arrived)
        found = probe(qube, dns)[1]
        check(f"  and TCP port 53 of the resolver is refused: {found}",
              not found and len(arrived) == before)
        found = command(qube.name, python(PAGE))
        check(f"  and a page opens by name: {found}", found[1] == b"a page of the internet\n")

    def knock(ports):
        """Someone outside, and a program here, send to these ports of the computer."""
        everyone = internet.COMPUTER.rsplit(".", 1)[0] + ".255"
        for pid, targets in ((other.pid, [internet.COMPUTER, everyone, internet.MDNS]),
                             ("self", ["127.0.0.1", internet.COMPUTER])):
            with internet.network(pid):
                for port in ports:
                    for target in targets:
                        with socket.socket(type=internet.UDP) as udp:
                            udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                            if pid != "self":
                                udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                               socket.inet_aton(internet.OTHER))
                            udp.sendto(SECRET.encode(), (target, port))
                    with socket.socket() as tcp:
                        tcp.settimeout(1)
                        tcp.connect_ex((targets[0], port))

    def unasked(qube, ports):
        """What arrives in the qube when someone knocks."""
        with subprocess.Popen(["runner/command.py", "--root", qube.name, python(LISTEN)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as client:
            check(f"{qube.name}: root listens on its card",
                  client.stdout.readline() == b"started\n")
            knock(ports)
            time.sleep(1)
            client.kill()
            return set(client.stdout.read().split())

    # Without protection: the rule allows everything, and passt lets one port in.
    unsafe = disks.replaced("nft", """[ "$1" = --interactive ] || exec REAL "$@"
sed -u "s/goto refuse/accept/g" | REAL "$@"
""")
    (disks.replaced("passt", 'exec REAL "${@/#none/%s}"\n' % OPEN) / "passt").rename(
        unsafe / "passt")
    a, b, bare = (Qube(name, private=disks.new_private(name, "256M"), **more) for name, more in (
        ("a", {"network": True}), ("open", {"network": True, "path": unsafe}), ("bare", {})))
    check("three qubes run", wait_for(lambda: all(
        command(qube.name, "true")[0] == 0 for qube in (a, b, bare)), 150))
    check(f"two of them have a passt and a table: {users()} {tables()}",
          len(users()) == len(tables()) == 2)
    found = command("bare", "ls /sys/class/net")
    check(f"the one without the setting has no network card: {found}", found[1] == b"lo\n")

    for what, text, wanted in [
            ("address", "ip -4 -o address show scope global | awk '{print $4}'",
             f"{network.ADDRESS}/32"),
            ("route", "ip route show default | cut -d' ' -f1-3", f"default via {network.GATEWAY}"),
            ("name server", "sort -u /etc/resolv.conf", f"nameserver {network.DNS}"),
            ("firewall", "nft list table ip qubes > /dev/null && echo there", "there")]:
        found = wait_for(lambda script=text, end=wanted: command("a", script, "--root")[
            1].decode().strip() == end, 20) or command("a", text, "--root")
        check(f"Fedora gets its {what} from the Qubes programs: {wanted} {found}", found is True)

    reached = probe(b, *addresses(), mdns, inside)
    check(f"without protection UDP reaches everything: {reached[0]}",
          reached[0] == [*addresses(), mdns, inside])
    check(f"  and so does TCP: {reached[1]}", reached[1] == [*addresses(), inside])
    check("  also port 53 of the resolver", probe(b, dns)[1] == [dns])
    found = unasked(b, [internet.OPEN_PORT])
    check(f"  and others get in: {found}", found == {b"UDP", b"TCP"})
    b.runner.send_signal(signal.SIGTERM)
    b.ends("SIGTERM", 0, "stopping")
    b = Qube("b", private=disks.new_private("b", "256M"), network=True)
    check("a second qube with protection runs", wait_for(
        lambda: command("b", "true")[0] == 0, 150))

    user = str(lockdown.FIRST_PASST + pathlib.Path(
        lockdown.QREXEC, "a").stat().st_uid - lockdown.FIRST_QREXEC)
    passt = pathlib.Path("/proc", str(child(a, "passt")))
    check("passt has no rights", internet.has_no_rights(
        (passt / "status").read_text(), user, True))
    found = (passt / "attr/apparmor/current").read_text().strip("\0\n")
    check(f"  and AppArmor limits it, profile: {found}", found == "passt (enforce)")
    for qube in a, b:
        check_refused(qube, "at first")
    internet.run("nft", "add", "table", "inet", "decoy")
    internet.run("nft", "flush", "ruleset")
    check(f"nft flush ruleset removes only another table: {tables()}", len(tables()) == 2)
    check_refused(a, "after nft flush ruleset")

    with socket.create_connection((INTERNET6, internet.PORT), timeout=5) as client:
        check("the internet has IPv6", client.recv(100) == internet.BANNER)
    card = command("a", "ls /sys/class/net | grep -v lo")[1].decode().strip()
    found = command("a", f"""set -e
        echo 0 > /proc/sys/net/ipv6/conf/{card}/disable_ipv6
        nft flush ruleset
        ip -6 address replace 2001:db8:1::2/64 dev {card} nodad
        ip -6 neighbour replace fe80::1 lladdr {network.GATEWAY_MAC} dev {card} nud permanent
        ip -6 route replace default via fe80::1 dev {card}""", "--root")
    check(f"the qube gives itself an IPv6 address and route: {found}", found[0] == 0)
    found = probe(a, f"{INTERNET6},{internet.PORT}")
    check(f"  and IPv6 still does not work: {found}", found == ([], []))

    opened = internet.ports(user, "udp") | internet.ports(user, "tcp")
    check(f"passt has ports open for what the qube asked, and listens on none: {opened}",
          opened and not internet.ports(user, "tcp", internet.LISTENS))
    found = unasked(a, sorted(opened | {internet.PORT, internet.MDNS_PORT, internet.OPEN_PORT}))
    check(f"  and nobody outside gets in: {found}", not found)
    now = internet.ports(user, "udp") | internet.ports(user, "tcp")
    check(f"  and no other port was opened: {now - opened}", now <= opened)

    for qube, program, name in (a, "nft", "firewall rule"), (b, "passt", "passt"):
        os.kill(child(qube, program), signal.SIGKILL)
        check(f"{qube.name}: the owner is told that its {name} ended", wait_for(
            lambda: f"without network, because its {name} ended" in qube.said(), 10))
        found = probe(qube, inside), command(qube.name, "echo on")
        check(f"  and it runs on without network: {found}",
              found == (([], []), (0, b"on\n", b"")))
    check(f"  and no passt and no table is left: {users()} {tables()}", not (users() or tables()))
    for qube in a, b:
        qube.runner.send_signal(signal.SIGTERM)
        qube.ends("SIGTERM", 0, "stopping")

    private = disks.DISKS / "a.img", disks.DISKS / "b.img"
    a, b = (Qube(name, private=path, network=True) for name, path in zip("ab", private))
    check("both run again", wait_for(lambda: all(
        command(name, "true")[0] == 0 for name in "ab"), 150) and len(users()) == 2)
    a.runner.kill()
    check("a runner is killed: its passt and its table are gone", wait_for(
        lambda: len(users()) == len(tables()) == 1, 10))
    check_refused(b, "after that")
    for qube in b, bare:
        qube.runner.send_signal(signal.SIGTERM)
        qube.ends("SIGTERM", 0, "stopping")
        check(f"  and nothing is left: {users()} {tables()}", not (users() or tables()))

    ours, terminal = os.openpty()
    termios.tcflow(terminal, termios.TCOOFF)  # like Ctrl-S
    began, answered = time.time(), pathlib.Path(lockdown.QREXEC, "a/qrexec.a")
    # Not the disk of the killed one: the runner says so before it starts the VM, and may wait then.
    a = Qube("a", private=private[1], network=True, terminal=terminal)
    os.close(terminal)
    check("a runs in a terminal that takes no text", wait_for(  # the killed one left its socket
        lambda: answered.exists() and answered.stat().st_mtime > began, 150))
    time.sleep(2)  # the runner now has something to say
    check("  and has its passt", len(users()) == 1 and a.runner.poll() is None)
    os.kill(child(a, "nft"), signal.SIGKILL)
    check("  and passt ends with the firewall rule", wait_for(lambda: not users(), 5))
    os.close(ours)
    a.runner.send_signal(signal.SIGHUP)  # as when the terminal is closed
    a.ends("its terminal is closed", 0, "")
    check("  and it was stopped cleanly", not disks.needs_recovery(private[1]))

    fresh = disks.new_private("fresh", "256M")
    for name, program, script, text in [
            ("old", "passt", "echo passt 0.0~git20240220.1e6f92b-1", "passt must be of"),
            ("norule", "nft", '[ "$1" != --interactive ] || exec sleep 60\nexec REAL "$@"',
             "the firewall rule for the network could not be set")]:
        qube = Qube(name, private=fresh, network=True, path=disks.replaced(program, script + "\n"))
        qube.ends(f"it does not start, {name}", 1, text, 30)
        check(f"  and nothing is left: {users()} {tables()}",
              not (users() or tables() or disks.mounted(fresh)))
    other.kill()
    other.wait()
