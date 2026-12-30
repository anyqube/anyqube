/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Derived from QubesOS/qubes-core-vchan-socket e1da6da (vchan/libvchan_private.h); changed for vsock. */
/*
 * The Qubes OS Project, http://www.qubes-os.org
 *
 * Copyright (C) 2020  Paweł Marczewski  <pawel@invisiblethingslab.com>
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
 *
 */

#ifndef _LIBVCHAN_PRIVATE_H
#define _LIBVCHAN_PRIVATE_H

#include <stdint.h>
#include <pthread.h>

#include "libvchan.h"
#include "ring.h"

struct libvchan {
    // listening socket (server, until a peer is accepted), then the connection
    int socket_fd;

    // CID the peer must have (server only)
    uint32_t peer_cid;

    // Blocking mode, see libvchan_set_blocking
    volatile int blocking;

    // Controls access to rings and state
    pthread_mutex_t mutex;

    pthread_t thread;

    // Thread started
    volatile int thread_started;

    // Thread exiting / exited
    volatile int shutdown;

    // For libvchan_is_open
    volatile int state;

    // libvchan_wait has reported the disconnect
    int disconnect_reported;

    // List of vchans whose sockets a forked child must close
    struct libvchan *next;

    // Notification about changes in ring (data added/removed) from user thread
    int user_event_pipe[2];

    // Notification about changes in ring (data added/removed) and connection
    // status
    int socket_event_pipe[2];

    // volatile EVTCHN state;
    struct ring read_ring;
    struct ring write_ring;

    // Sending failed; the peer may still have data for us
    int write_closed;

    // Client connection: where to, and 0 pending, 1 connected, -1 failed
    uint32_t connect_cid;
    uint32_t connect_port;
    int connect_result;

    // Pipe behind libvchan_client_init_async(): the user's end and the thread's
    int connect_watch_fd;
    int connect_notify_fd;
};

void *libvchan__server(void *arg);
void *libvchan__client(void *arg);
void *libvchan__connector(void *arg);
/* Clears libvchan_fd_for_select(), unless it signals a disconnect that libvchan_wait
 * has not reported yet. Call with the mutex held. */
void libvchan__clear_events(libvchan_t *ctrl);
int libvchan__drain_pipe(int fd);
/* Only the process that opened a vchan may keep its socket open. Otherwise the peer
 * would not notice the end of that process while a child it forked still runs. */
void libvchan__track(libvchan_t *ctrl);
void libvchan__untrack(libvchan_t *ctrl); /* also closes the socket */
void libvchan__set_socket(libvchan_t *ctrl, int fd); /* closes the old one */
/* Retries until connected, or until libvchan_close() asks the thread to stop. In a
 * qube it gives up after about 10 seconds, with errno ETIMEDOUT. */
int libvchan__connect(libvchan_t *ctrl);

/* The system calls behind the vchan. The real one uses AF_VSOCK; the unit tests
 * replace it with local sockets. */
struct libvchan_transport {
    int (*local_cid)(uint32_t *cid);
    /* Returns a non-blocking listening socket, or -1 with errno. */
    int (*listen)(uint32_t port);
    /* Accepts one peer and reports its CID. -1 with errno EAGAIN if none. */
    int (*accept)(int listen_fd, uint32_t *peer_cid);
    /* One connection attempt. Returns a connected socket or -1 with errno. */
    int (*connect)(uint32_t cid, uint32_t port);
};
extern const struct libvchan_transport libvchan__vsock_transport;
void libvchan__set_transport(const struct libvchan_transport *transport);
const struct libvchan_transport *libvchan__get_transport(void);

#define VCHAN_HOST_CID 2u
#define VCHAN_MAX_CID 0xffffu
#define VCHAN_MAX_PORT 0xffffu
#define VCHAN_QUBE_PORT_BASE 0x10000u

/* Host listens, qube connects. 0 when CID or port is outside the scheme. */
static inline uint32_t libvchan__host_port(uint32_t cid, uint32_t port) {
    if (cid < 3 || cid > VCHAN_MAX_CID || port == 0 || port > VCHAN_MAX_PORT)
        return 0;
    return (cid << 16) | port;
}

/* Qube listens, host connects. 0 when the port is outside the scheme. */
static inline uint32_t libvchan__qube_port(uint32_t port) {
    if (port == 0 || port > VCHAN_MAX_PORT)
        return 0;
    return VCHAN_QUBE_PORT_BASE + port;
}

#endif
