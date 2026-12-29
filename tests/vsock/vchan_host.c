/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The host's half of the bulk test, on the vchan library. Before the qube
 * connects, it checks over real vsock that a connection from the host's own
 * CID, which is not the qube's, is refused. */
#include <linux/vm_sockets.h>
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
    int bad = wrong_cid_is_refused(c, cid);
    if (!bad) {
        printf("listening\n");
        bad = bulk_recv(c) || bulk_send(c);
    }
    libvchan_close(c);
    printf("ANYQUBE-HOST bulk %s\n", bad ? "FAIL" : "PASS");
    return bad ? 1 : 0;
}
