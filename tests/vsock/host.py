# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's half of the hello exchange. Exits 0 when the right qube says hello."""
import os
import socket
import sys
import zlib

HELLO = b"anyqube-hello 1\n"
VCHAN_PORT_QUBESDB = 111
VCHAN_PORT_BULK = 112
BULK_BYTES = 100 * 1024 * 1024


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


def bulk(conn):
    """Take 100 MiB and its CRC-32 from the qube, then send the same back."""
    crc, left = 0, BULK_BYTES
    buf = bytearray(1 << 20)
    while left:
        n = conn.recv_into(buf, min(left, len(buf)))
        if not n:
            return False
        crc = zlib.crc32(memoryview(buf)[:n], crc)
        left -= n
    tail = b""
    while len(tail) < 4:
        part = conn.recv(4 - len(tail))
        if not part:
            return False
        tail += part
    if int.from_bytes(tail, "big") != crc:
        return False
    block, crc, left = os.urandom(1 << 20), 0, BULK_BYTES
    while left:
        part = block[: min(left, len(block))]
        conn.sendall(part)
        crc = zlib.crc32(part, crc)
        left -= len(part)
    conn.sendall(crc.to_bytes(4, "big"))
    return True


def serve(server, cid, handler):
    """Accept connections until the qube itself connects, then run handler."""
    while True:
        conn, (peer, _port) = server.accept()
        with conn:
            conn.settimeout(30)
            if peer != cid:
                print(f"refused CID {peer}", flush=True)
                continue
            return handler(conn)


def listen(cid, vchan_port, timeout):
    server = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    server.settimeout(timeout)
    server.bind((socket.VMADDR_CID_ANY, host_port(cid, vchan_port)))
    server.listen(1)
    return server


def main(cid, timeout=60):
    with listen(cid, VCHAN_PORT_QUBESDB, timeout) as hello, \
            listen(cid, VCHAN_PORT_BULK, timeout) as bulk_server:
        print("listening", flush=True)
        ok = serve(hello, cid, lambda conn: answer(conn, cid))
        print("ANYQUBE-HOST hello", "PASS" if ok else "FAIL", flush=True)
        if not ok:
            return 1
        ok = serve(bulk_server, cid, bulk)
        print("ANYQUBE-HOST bulk", "PASS" if ok else "FAIL", flush=True)
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
