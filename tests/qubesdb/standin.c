/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Stands in for vsock so that a host and a qube can run on one computer. It is
 * preloaded into the QubesDB and qrexec programs and is not part of the vchan library.
 *
 * As with vsock, the listener learns the peer's CID from the connection and not
 * from what the peer says: a client binds to a name with its CID in it. Two qubes can
 * listen on the same port, so the name of a listener has its CID in it too.
 *   STANDIN_CID       the CID this process believes it has
 *   STANDIN_SEEN_CID  the CID others see, if different (a qube that lies)
 * Abstract names cannot be bound twice and vanish with the socket, like ports. */
#define _GNU_SOURCE
#include <errno.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "libvchan_private.h"

static uint32_t own_cid, seen_cid;

static uint32_t cid_from_env(const char *name, uint32_t fallback)
{
    const char *s = getenv(name);
    char *end;
    if (!s)
        return fallback;
    unsigned long v = strtoul(s, &end, 10);
    if (!*s || *end || v < VCHAN_HOST_CID || v > VCHAN_MAX_CID) {
        fprintf(stderr, "bad %s\n", name);
        exit(1);
    }
    return (uint32_t)v;
}

/* sun_path[0] stays 0, which makes the name abstract. */
static socklen_t address(struct sockaddr_un *a, const char *kind,
                         uint32_t cid, uint32_t n, uint32_t count)
{
    memset(a, 0, sizeof(*a));
    a->sun_family = AF_UNIX;
    int len = snprintf(a->sun_path + 1, sizeof(a->sun_path) - 1,
                       "anyqube-%s-%u-%u-%u", kind, cid, n, count);
    return (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + (size_t)len);
}

static int fail(int fd)
{
    int saved = errno;
    if (fd >= 0)
        close(fd);
    errno = saved;
    return -1;
}

static int s_local_cid(uint32_t *cid) { *cid = own_cid; return 0; }

static int s_listen(uint32_t port)
{
    struct sockaddr_un a;
    socklen_t len = address(&a, "port", own_cid, port, 0);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0 || bind(fd, (struct sockaddr *)&a, len) || listen(fd, 1)) {
        perror("stand-in listen");
        return fail(fd);
    }
    return fd;
}

static int s_accept(int listen_fd, uint32_t *peer_cid)
{
    struct sockaddr_un a;
    socklen_t len = sizeof(a);
    memset(&a, 0, sizeof(a));
    int fd = accept4(listen_fd, (struct sockaddr *)&a, &len, SOCK_CLOEXEC);
    if (fd < 0)
        return -1;
    a.sun_path[sizeof(a.sun_path) - 1] = 0;
    if (sscanf(a.sun_path + 1, "anyqube-peer-%u-", peer_cid) != 1) {
        errno = ECONNABORTED;
        return fail(fd);
    }
    fprintf(stderr, "stand-in: connection from CID %u\n", *peer_cid);
    return fd;
}

static int s_connect(uint32_t cid, uint32_t port)
{
    static atomic_uint count; /* one process can hold several connections */
    struct sockaddr_un from, to;
    if (own_cid != VCHAN_HOST_CID && cid != VCHAN_HOST_CID) { /* two qubes */
        errno = ENETUNREACH;
        return -1;
    }
    socklen_t from_len = address(&from, "peer", seen_cid, (uint32_t)getpid(),
                                 atomic_fetch_add(&count, 1));
    socklen_t to_len = address(&to, "port", cid, port, 0);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0 || bind(fd, (struct sockaddr *)&from, from_len) ||
        connect(fd, (struct sockaddr *)&to, to_len))
        return fail(fd);
    return fd;
}

static const struct libvchan_transport standin = {
    s_local_cid, s_listen, s_accept, s_connect,
};

__attribute__((constructor)) static void use_standin(void)
{
    own_cid = cid_from_env("STANDIN_CID", 0);
    seen_cid = cid_from_env("STANDIN_SEEN_CID", own_cid);
    libvchan__set_transport(&standin);
}
