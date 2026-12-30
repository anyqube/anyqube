/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Lets qrexec's own tests talk to our vchan library. Those tests play the other end on
 * a socket called vchan.LISTENER.PEER.PORT.sock in VCHAN_SOCKET_DIR, where the host is
 * domain 0. Preloaded, and not part of the library. The tests do not say which qube
 * they are, so the check of the peer's CID is not tested here. */
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "libvchan_private.h"

static uint32_t own; /* 0 is the host */

static int a_local_cid(uint32_t *cid) { *cid = own ? own : VCHAN_HOST_CID; return 0; }

/* Undoes the address scheme in docs/design.md. */
static int open_socket(int listening, uint32_t qube, uint32_t port)
{
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    uint32_t listener = listening ? own : qube, peer = listening ? qube : own;
    const char *dir = getenv("VCHAN_SOCKET_DIR");
    int n = snprintf(a.sun_path, sizeof(a.sun_path), "%s/vchan.%u.%u.%u.sock",
                     dir ? dir : "/nonexistent", listener, peer, port & VCHAN_MAX_PORT);
    if (n >= (int)sizeof(a.sun_path)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | (listening ? SOCK_NONBLOCK : 0), 0);
    if (fd < 0)
        return -1;
    if (listening)
        unlink(a.sun_path); /* unlike a vsock port, it outlives a killed listener */
    if (listening ? bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 1)
                  : connect(fd, (struct sockaddr *)&a, sizeof(a))) {
        int saved = errno;
        close(fd);
        errno = saved;
        return -1;
    }
    return fd;
}

static int a_listen(uint32_t port) { return open_socket(1, own ? 0 : port >> 16, port); }

static int a_connect(uint32_t cid, uint32_t port) { return open_socket(0, own ? 0 : cid, port); }

static int a_accept(int fd, uint32_t *peer)
{
    struct sockaddr_un a = { 0 };
    socklen_t len = sizeof(a);
    if (getsockname(fd, (struct sockaddr *)&a, &len))
        return -1;
    const char *name = strrchr(a.sun_path, '/');
    if (!name || sscanf(name, "/vchan.%*u.%u.", peer) != 1)
        abort();
    if (!*peer)
        *peer = VCHAN_HOST_CID;
    return accept4(fd, NULL, NULL, SOCK_CLOEXEC);
}

static const struct libvchan_transport adapter = {
    a_local_cid, a_listen, a_accept, a_connect,
};

__attribute__((constructor)) static void use_adapter(void)
{
    const char *s = getenv("VCHAN_DOMAIN");
    own = s ? (uint32_t)strtoul(s, NULL, 10) : 0;
    libvchan__set_transport(&adapter);
}
