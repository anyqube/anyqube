/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The qube's half of the hello exchange, and the host port scheme. */
#ifndef ANYQUBE_HELLO_H
#define ANYQUBE_HELLO_H

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define HELLO "anyqube-hello 1\n"
#define VCHAN_PORT_QUBESDB 111u

/* Returns 0 when the CID or port is outside the scheme in docs/design.md. */
static inline uint32_t host_port(uint32_t cid, uint32_t vchan_port)
{
    if (cid < 3 || cid > 0xffff || vchan_port == 0 || vchan_port > 0xffff)
        return 0;
    return (cid << 16) | vchan_port;
}

/* Sends the greeting and checks the reply names our own CID. 0 on success. */
static inline int say_hello(int fd, uint32_t cid)
{
    char want[64], got[64];
    size_t done = 0, len = strlen(HELLO);
    int want_len = snprintf(want, sizeof(want), "anyqube-welcome %u\n", cid);

    while (done < len) {
        ssize_t n = write(fd, HELLO + done, len - done);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        done += (size_t)n;
    }
    for (done = 0; done < (size_t)want_len;) {
        ssize_t n = read(fd, got + done, (size_t)want_len - done);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        done += (size_t)n;
    }
    return memcmp(want, got, done) ? -1 : 0;
}

#endif
