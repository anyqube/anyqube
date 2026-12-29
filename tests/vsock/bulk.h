/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The qube's half of the bulk test: 100 MiB each way over a vchan, with a CRC-32
 * after each direction. tests/vsock/vchan_host.c is the other half. */
#ifndef ANYQUBE_BULK_H
#define ANYQUBE_BULK_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "libvchan.h"

#define VCHAN_PORT_BULK 112
#define VCHAN_PORT_BULK_QUBE 113 /* the qube listens, the host connects */
#define BULK_BYTES (100u * 1024 * 1024)
#define BULK_CHUNK 65536

static inline uint32_t crc32_update(uint32_t crc, const uint8_t *p, size_t n)
{
    static uint32_t table[256];
    if (!table[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++)
                c = (c & 1) ? 0xedb88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
    crc = ~crc;
    while (n--)
        crc = table[(crc ^ *p++) & 0xff] ^ (crc >> 8);
    return ~crc;
}

/* Sends BULK_BYTES of pseudo-random data, then its CRC-32 (big endian). */
static inline int bulk_send(libvchan_t *c)
{
    static uint8_t buf[BULK_CHUNK];
    uint32_t crc = 0, x = 2463534242u;

    for (size_t sent = 0; sent < BULK_BYTES; sent += BULK_CHUNK) {
        for (size_t i = 0; i < BULK_CHUNK; i++) {
            x ^= x << 13; x ^= x >> 17; x ^= x << 5;
            buf[i] = (uint8_t)x;
        }
        crc = crc32_update(crc, buf, BULK_CHUNK);
        if (libvchan_send(c, buf, BULK_CHUNK) != BULK_CHUNK)
            return -1;
    }
    uint8_t tail[4] = { crc >> 24, crc >> 16, crc >> 8, crc };
    return libvchan_send(c, tail, 4) == 4 ? 0 : -1;
}

/* Receives BULK_BYTES and checks the CRC-32 that follows. */
static inline int bulk_recv(libvchan_t *c)
{
    static uint8_t buf[BULK_CHUNK];
    uint32_t crc = 0;

    for (size_t got = 0; got < BULK_BYTES; got += BULK_CHUNK) {
        if (libvchan_recv(c, buf, BULK_CHUNK) != BULK_CHUNK)
            return -1;
        crc = crc32_update(crc, buf, BULK_CHUNK);
    }
    uint8_t tail[4];
    if (libvchan_recv(c, tail, 4) != 4)
        return -1;
    uint32_t want = (uint32_t)tail[0] << 24 | tail[1] << 16 | tail[2] << 8 | tail[3];
    if (want != crc) {
        printf("bulk: checksum %08x, expected %08x\n", crc, want);
        return -1;
    }
    return 0;
}

static inline int bulk_test(void)
{
    libvchan_t *c = libvchan_client_init(0, VCHAN_PORT_BULK);
    if (!c) {
        printf("bulk: cannot connect\n");
        return -1;
    }
    int ret = bulk_send(c) || bulk_recv(c);
    libvchan_close(c);
    return ret;
}

/* The other direction, as qrexec, sound and display use it: the qube listens. */
static inline int bulk_test_listen(void)
{
    libvchan_t *c = libvchan_server_init(0, VCHAN_PORT_BULK_QUBE, BULK_CHUNK, BULK_CHUNK);
    if (!c) {
        printf("bulk listen: cannot listen\n");
        return -1;
    }
    int ret = bulk_send(c) || bulk_recv(c);
    libvchan_close(c); /* the host must see the disconnect */
    return ret;
}

#endif
