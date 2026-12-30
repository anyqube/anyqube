/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Derived from QubesOS/qubes-core-vchan-socket e1da6da (vchan/init.c); changed for vsock. */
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

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <pthread.h>

#include "libvchan.h"
#include "libvchan_private.h"

#define DEFAULT_CLIENT_RING 65536

/* Works out which socket to listen on or connect to, and who may be the peer.
 * Returns 0, or -1 with errno EINVAL when domain or port is outside the scheme
 * in docs/design.md. */
static int resolve(int is_server, int domain, int port,
                   uint32_t *socket_cid, uint32_t *socket_port,
                   uint32_t *peer_cid) {
    uint32_t local;
    uint32_t p = port > 0 ? (uint32_t)port : 0;

    if (libvchan__get_transport()->local_cid(&local))
        return -1;

    if (local == VCHAN_HOST_CID) {
        /* On the host, domain is the qube. */
        if (domain < 3 || domain > (int)VCHAN_MAX_CID)
            goto invalid;
        *peer_cid = (uint32_t)domain;
        if (is_server)
            *socket_port = libvchan__host_port(*peer_cid, p);
        else
            *socket_port = libvchan__qube_port(p);
    } else if (local >= 3 && local <= VCHAN_MAX_CID) {
        /* In a qube, the only peer is the host, called domain 0. */
        if (domain != 0)
            goto invalid;
        *peer_cid = VCHAN_HOST_CID;
        if (is_server)
            *socket_port = libvchan__qube_port(p);
        else
            *socket_port = libvchan__host_port(local, p);
    } else {
        goto invalid;
    }
    *socket_cid = *peer_cid;
    return *socket_port ? 0 : (errno = EINVAL, -1);

invalid:
    errno = EINVAL;
    return -1;
}

static libvchan_t *init(size_t read_min, size_t write_min) {
    libvchan_t *ctrl = malloc(sizeof(*ctrl));
    if (!ctrl)
        return NULL;

    memset(ctrl, 0, sizeof(*ctrl));
    ctrl->socket_fd = -1;
    ctrl->blocking = 1;
    ctrl->connect_watch_fd = -1;
    ctrl->connect_notify_fd = -1;
    ctrl->user_event_pipe[0] = ctrl->user_event_pipe[1] = -1;
    ctrl->socket_event_pipe[0] = ctrl->socket_event_pipe[1] = -1;

    if (pthread_mutex_init(&ctrl->mutex, NULL)) {
        perror("pthread_mutex_init");
        free(ctrl);
        return NULL;
    }

    if (pipe2(ctrl->user_event_pipe, O_NONBLOCK|O_CLOEXEC) ||
        pipe2(ctrl->socket_event_pipe, O_NONBLOCK|O_CLOEXEC)) {
        perror("pipe");
        libvchan_close(ctrl);
        return NULL;
    }

    if (ring_init(&ctrl->read_ring, read_min) ||
        ring_init(&ctrl->write_ring, write_min)) {
        perror("ring_init");
        libvchan_close(ctrl);
        return NULL;
    }

    libvchan__track(ctrl);
    return ctrl;
}

libvchan_t *libvchan_server_init(int domain, int port, size_t read_min, size_t write_min) {
    uint32_t cid, vport, peer;

    if (resolve(1, domain, port, &cid, &vport, &peer))
        return NULL;

    libvchan_t *ctrl = init(read_min, write_min);
    if (!ctrl)
        return NULL;

    ctrl->peer_cid = peer;
    libvchan__set_socket(ctrl, libvchan__get_transport()->listen(vport));
    if (ctrl->socket_fd < 0) {
        libvchan_close(ctrl);
        return NULL;
    }

    ctrl->state = VCHAN_WAITING;

    if (pthread_create(&ctrl->thread, NULL, libvchan__server, ctrl)) {
        perror("pthread_create");
        libvchan_close(ctrl);
        return NULL;
    }
    ctrl->thread_started = 1;

    return ctrl;
}

static void close_fd(int *fd) {
    if (*fd >= 0) {
        close(*fd);
        *fd = -1;
    }
}

/* A client vchan that knows where to connect, with no thread yet. */
static libvchan_t *client_new(int domain, int port) {
    uint32_t cid, vport, peer;

    if (resolve(0, domain, port, &cid, &vport, &peer))
        return NULL;

    libvchan_t *ctrl = init(DEFAULT_CLIENT_RING, DEFAULT_CLIENT_RING);
    if (!ctrl)
        return NULL;

    ctrl->peer_cid = peer;
    ctrl->connect_cid = cid;
    ctrl->connect_port = vport;
    return ctrl;
}

static libvchan_t *start(libvchan_t *ctrl, void *(*thread)(void *)) {
    if (pthread_create(&ctrl->thread, NULL, thread, ctrl)) {
        perror("pthread_create");
        libvchan_close(ctrl);
        return NULL;
    }
    ctrl->thread_started = 1;
    return ctrl;
}

libvchan_t *libvchan_client_init(int domain, int port) {
    libvchan_t *ctrl = client_new(domain, port);
    if (!ctrl)
        return NULL;

    libvchan__set_socket(ctrl, libvchan__connect(ctrl));
    if (ctrl->socket_fd < 0) {
        libvchan_close(ctrl);
        return NULL;
    }

    ctrl->state = VCHAN_CONNECTED;
    ctrl->connect_result = 1;
    return start(ctrl, libvchan__client);
}

libvchan_t *libvchan_client_init_async(int domain, int port, int *watch_fd) {
    int pipe_fds[2];
    libvchan_t *ctrl = client_new(domain, port);
    if (!ctrl)
        return NULL;

    if (pipe2(pipe_fds, O_CLOEXEC) < 0) {
        libvchan_close(ctrl);
        return NULL;
    }
    ctrl->connect_watch_fd = pipe_fds[0];
    ctrl->connect_notify_fd = pipe_fds[1];
    *watch_fd = pipe_fds[0];

    ctrl->state = VCHAN_WAITING;
    return start(ctrl, libvchan__connector);
}

int libvchan_client_init_async_finish(libvchan_t *ctrl, bool blocking) {
    pthread_mutex_lock(&ctrl->mutex);
    int result = ctrl->connect_result;
    pthread_mutex_unlock(&ctrl->mutex);
    if (result <= 0)
        return result ? -1 : 1;

    close_fd(&ctrl->connect_watch_fd);
    libvchan_set_blocking(ctrl, blocking);
    return 0;
}

void libvchan_close(libvchan_t *ctrl) {
    if (!ctrl)
        return;

    if (ctrl->thread_started) {
        pthread_mutex_lock(&ctrl->mutex);
        ctrl->shutdown = 1;
        pthread_mutex_unlock(&ctrl->mutex);
        uint8_t byte = 0;
        /* A full pipe already means the thread has a wake-up pending. */
        if (write(ctrl->user_event_pipe[1], &byte, 1) != 1 &&
            errno != EAGAIN) {
            perror("write close");
        }
        pthread_join(ctrl->thread, NULL);
    }

    libvchan__untrack(ctrl);
    close_fd(&ctrl->connect_watch_fd);
    close_fd(&ctrl->connect_notify_fd);
    close_fd(&ctrl->user_event_pipe[0]);
    close_fd(&ctrl->user_event_pipe[1]);
    close_fd(&ctrl->socket_event_pipe[0]);
    close_fd(&ctrl->socket_event_pipe[1]);
    if (ctrl->read_ring.data)
        ring_destroy(&ctrl->read_ring);
    if (ctrl->write_ring.data)
        ring_destroy(&ctrl->write_ring);

    pthread_mutex_destroy(&ctrl->mutex);
    free(ctrl);
}

EVTCHN libvchan_fd_for_select(libvchan_t *ctrl) {
    return ctrl->socket_event_pipe[0];
}
