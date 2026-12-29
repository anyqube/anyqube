# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's half of the hello exchange. Exits 0 when the right qube says hello."""
import socket
import sys

HELLO = b"anyqube-hello 1\n"
VCHAN_PORT_QUBESDB = 111


def host_port(cid, vchan_port):
    if not 3 <= cid <= 0xFFFF or not 1 <= vchan_port <= 0xFFFF:
        raise ValueError("CID or port outside the scheme in docs/design.md")
    return (cid << 16) | vchan_port


def answer(conn, cid):
    """Read exactly one greeting and reply. True when the greeting was right."""
    got = b""
    while len(got) < len(HELLO):
        part = conn.recv(len(HELLO) - len(got))
        if not part:
            return False
        got += part
    if got != HELLO:
        return False
    conn.sendall(b"anyqube-welcome %d\n" % cid)
    return True


def main(cid, timeout=60):
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as server:
        server.settimeout(timeout)
        server.bind((socket.VMADDR_CID_ANY, host_port(cid, VCHAN_PORT_QUBESDB)))
        server.listen(1)
        print("listening", flush=True)
        while True:
            conn, (peer, _port) = server.accept()
            with conn:
                conn.settimeout(10)
                if peer != cid:
                    print(f"refused CID {peer}", flush=True)
                    continue
                ok = answer(conn, cid)
                print("ANYQUBE-HOST", "PASS" if ok else "FAIL", flush=True)
                return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
