/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The host's half of the bulk test, on the vchan library. Before the qube
 * connects, it checks over real vsock that a connection from the host's own
 * CID, which is not the qube's, is refused. */
#define _POSIX_C_SOURCE 200809L
#include <linux/vm_sockets.h>
#include <poll.h>
#include <time.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include "bulk.h"

/* Connects from the host to the port that belongs to the qube. */
static int wrong_cid_is_refused(libvchan_t *server, unsigned int cid)
{
    struct sockaddr_vm addr = {
        .svm_family = AF_VSOCK,
        .svm_cid = VMADDR_CID_LOCAL, /* loopback: needs vsock_loopback */
        .svm_port = (cid << 16) | VCHAN_PORT_BULK,
    };
    struct timeval limit = { .tv_sec = 5 };
    char byte;

    int fd = socket(AF_VSOCK, SOCK_STREAM, 0);
    if (fd < 0 || setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)) ||
        connect(fd, (struct sockaddr *)&addr, sizeof(addr))) {
        perror("wrong CID: cannot connect");
        return -1;
    }
    /* The server must close it: end of file, not silence until the time limit. */
    ssize_t n = recv(fd, &byte, 1, 0);
    close(fd);
    if (n != 0 || libvchan_is_open(server) != VCHAN_WAITING) {
        printf("wrong CID: not refused\n");
        return -1;
    }
    printf("wrong CID: refused\n");
    return 0;
}

/* The host connects to a qube that is not running yet: the qube listens. The
 * connection must succeed once it does; after the qube closes, the host must
 * see the disconnect within 5 seconds. */
static int connect_to_listening_qube(libvchan_t *c, int watch)
{
    struct pollfd p = { .fd = watch, .events = POLLIN };
    int ret;

    do
        ret = libvchan_client_init_async_finish(c, true);
    while (ret == 1 && poll(&p, 1, 90000) > 0);
    if (ret) {
        printf("qube listens: not connected\n");
        return -1;
    }
    if (bulk_recv(c) || bulk_send(c))
        return -1;

    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    do {
        nanosleep(&(struct timespec){ .tv_nsec = 10000000 }, NULL);
        clock_gettime(CLOCK_MONOTONIC, &t1);
    } while (libvchan_is_open(c) != VCHAN_DISCONNECTED &&
             t1.tv_sec - t0.tv_sec < 5);
    if (libvchan_is_open(c) != VCHAN_DISCONNECTED) {
        printf("qube listens: no disconnect within 5 seconds\n");
        return -1;
    }
    printf("qube listens: disconnect seen\n");
    return 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    alarm(120); /* a hang is a failure */
    if (argc != 2)
        return 2;
    unsigned int cid = (unsigned int)strtoul(argv[1], NULL, 10);

    libvchan_t *c = libvchan_server_init((int)cid, VCHAN_PORT_BULK,
                                         BULK_CHUNK, BULK_CHUNK);
    if (!c) {
        perror("libvchan_server_init");
        return 1;
    }
    int watch = -1;
    /* Started before the VM boots; it retries until the qube listens. */
    libvchan_t *q = libvchan_client_init_async((int)cid, VCHAN_PORT_BULK_QUBE, &watch);
    if (!q) {
        perror("libvchan_client_init_async");
        return 1;
    }
    int bad = wrong_cid_is_refused(c, cid);
    if (!bad) {
        printf("listening\n");
        bad = bulk_recv(c) || bulk_send(c) || connect_to_listening_qube(q, watch);
    }
    libvchan_close(c);
    libvchan_close(q);
    printf("ANYQUBE-HOST bulk %s\n", bad ? "FAIL" : "PASS");
    return bad ? 1 : 0;
}
