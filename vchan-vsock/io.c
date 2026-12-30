/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Derived from QubesOS/qubes-core-vchan-socket e1da6da (vchan/io.c); changed for vsock. */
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

#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <time.h>
#include "libvchan.h"
#include "libvchan_private.h"

/* all: the call must move exactly `size` bytes (recv, send); otherwise it may
 * move fewer (read, write). In blocking mode both wait; read waits only for
 * the first byte, and write and send wait until everything has moved. */
static int do_read(libvchan_t *ctrl, void *data, size_t size, int all);
static int do_write(libvchan_t *ctrl, const void *data, size_t size, int all);
static int wait_event(libvchan_t *ctrl);

int libvchan_read(libvchan_t *ctrl, void *data, size_t size) {
    return do_read(ctrl, data, size, 0);
}

int libvchan_recv(libvchan_t *ctrl, void *data, size_t size) {
    return do_read(ctrl, data, size, 1);
}

int libvchan_write(libvchan_t *ctrl, const void *data, size_t size) {
    return do_write(ctrl, data, size, 0);
}

int libvchan_send(libvchan_t *ctrl, const void *data, size_t size) {
    return do_write(ctrl, data, size, 1);
}

void libvchan_set_blocking(libvchan_t *ctrl, bool blocking) {
    if (!ctrl)
        abort(); /* this call has no way to report an error */
    pthread_mutex_lock(&ctrl->mutex);
    ctrl->blocking = blocking;
    pthread_mutex_unlock(&ctrl->mutex);
}

/* Tell the thread that the rings changed. Call with the mutex held. */
static void kick_thread(libvchan_t *ctrl) {
    uint8_t byte = 0;
    /* A full pipe already holds a wake-up, so EAGAIN is fine. */
    if (write(ctrl->user_event_pipe[1], &byte, 1) != 1 &&
        errno != EAGAIN && errno != EWOULDBLOCK)
        perror("write user pipe");
}

static int do_read(libvchan_t *ctrl, void *data, size_t size, int all) {
    size_t done = 0;

    if (size > INT_MAX)
        size = INT_MAX; /* the return value is an int */

    pthread_mutex_lock(&ctrl->mutex);
    if (!ctrl->blocking && all && ring_filled(&ctrl->read_ring) < size) {
        int state = ctrl->state;
        pthread_mutex_unlock(&ctrl->mutex);
        if (state == VCHAN_DISCONNECTED) {
            errno = EPIPE;
            return -1;
        }
        return 0;
    }

    for (;;) {
        size_t n = ring_filled(&ctrl->read_ring);
        if (all && ctrl->blocking && size <= ctrl->read_ring.size && n < size) {
            /* The whole request fits in the ring: take nothing until all of
             * it is there, so a failed recv leaves the data readable. */
            if (ctrl->state == VCHAN_DISCONNECTED) {
                pthread_mutex_unlock(&ctrl->mutex);
                errno = EPIPE;
                return -1;
            }
            pthread_mutex_unlock(&ctrl->mutex);
            if (wait_event(ctrl) < 0)
                return -1;
            pthread_mutex_lock(&ctrl->mutex);
            continue;
        }
        if (n > size - done)
            n = size - done;
        if (n > 0) {
            memcpy((uint8_t *)data + done, ring_head(&ctrl->read_ring), n);
            ring_advance_head(&ctrl->read_ring, n);
            done += n;
            libvchan__clear_events(ctrl);
            kick_thread(ctrl);
        }
        if (done == size || (done > 0 && !all))
            break;
        if (!ctrl->blocking) {
            /* only read gets here: nothing to read right now */
            int state = ctrl->state;
            pthread_mutex_unlock(&ctrl->mutex);
            if (state == VCHAN_DISCONNECTED) {
                errno = EPIPE;
                return -1;
            }
            return 0;
        }
        if (ctrl->state == VCHAN_DISCONNECTED) {
            /* Disconnected too early. */
            pthread_mutex_unlock(&ctrl->mutex);
            errno = EPIPE;
            return -1;
        }
        pthread_mutex_unlock(&ctrl->mutex);
        if (wait_event(ctrl) < 0)
            return -1;
        pthread_mutex_lock(&ctrl->mutex);
    }

    pthread_mutex_unlock(&ctrl->mutex);
    return (int)done;
}

static int do_write(libvchan_t *ctrl, const void *data, size_t size, int all) {
    size_t done = 0;

    if (size > INT_MAX)
        size = INT_MAX; /* the return value is an int */

    pthread_mutex_lock(&ctrl->mutex);
    for (;;) {
        /* Checked before queueing: after a failed send the ring is empty. */
        if (ctrl->state == VCHAN_DISCONNECTED || ctrl->write_closed) {
            pthread_mutex_unlock(&ctrl->mutex);
            errno = EPIPE;
            return -1;
        }
        if (!ctrl->blocking && all && ring_available(&ctrl->write_ring) < size - done) {
            pthread_mutex_unlock(&ctrl->mutex);
            return 0;
        }

        size_t n = ring_available(&ctrl->write_ring);
        if (n > size - done)
            n = size - done;
        if (n > 0) {
            memcpy(ring_tail(&ctrl->write_ring), (const uint8_t *)data + done, n);
            ring_advance_tail(&ctrl->write_ring, n);
            done += n;
            kick_thread(ctrl);
        }
        if (done == size)
            break;
        if (!ctrl->blocking) {
            /* only write gets here: no room right now */
            pthread_mutex_unlock(&ctrl->mutex);
            return (int)done;
        }
        pthread_mutex_unlock(&ctrl->mutex);
        if (wait_event(ctrl) < 0)
            return -1;
        pthread_mutex_lock(&ctrl->mutex);
    }

    pthread_mutex_unlock(&ctrl->mutex);
    return (int)done;
}

/* Waits for any change. Leaves a disconnect for libvchan_wait to report. */
static int wait_event(libvchan_t *ctrl) {
    struct pollfd fds[1];
    fds[0].fd = ctrl->socket_event_pipe[0];
    fds[0].events = POLLIN;
    /* Nothing else will happen after a disconnect. */
    while (libvchan_is_open(ctrl) != VCHAN_DISCONNECTED && poll(fds, 1, -1) < 0) {
        if (errno != EINTR) {
            perror("poll wait");
            return -1;
        }
    }

    pthread_mutex_lock(&ctrl->mutex);
    libvchan__clear_events(ctrl);
    pthread_mutex_unlock(&ctrl->mutex);
    return 0;
}

int libvchan_wait(libvchan_t *ctrl) {
    if (wait_event(ctrl) < 0)
        return -1;
    pthread_mutex_lock(&ctrl->mutex);
    if (ctrl->disconnect_reported) {
        /* The caller missed it. qrexec-agent does while it starts, and then calls this
         * in a loop: neither hang nor use a full processor core. */
        pthread_mutex_unlock(&ctrl->mutex);
        nanosleep(&(struct timespec){ .tv_nsec = 100 * 1000 * 1000 }, NULL);
        return 0;
    }
    if (ctrl->state == VCHAN_DISCONNECTED) {
        ctrl->disconnect_reported = 1;
        libvchan__clear_events(ctrl);
    }
    pthread_mutex_unlock(&ctrl->mutex);
    return 0;
}

void libvchan__clear_events(libvchan_t *ctrl) {
    libvchan__drain_pipe(ctrl->socket_event_pipe[0]);
    uint8_t byte = 0;
    if (ctrl->state == VCHAN_DISCONNECTED && !ctrl->disconnect_reported &&
        write(ctrl->socket_event_pipe[1], &byte, 1) != 1 &&
        errno != EAGAIN && errno != EWOULDBLOCK)
        perror("write");
}

int libvchan__drain_pipe(int fd) {
    const int BUF_SIZE = 16;

    uint8_t buf[BUF_SIZE];
    int ret;
    do {
        ret = read(fd, buf, BUF_SIZE);
    } while (ret == BUF_SIZE);
    if (ret < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
        perror("read drain_pipe");
        return -1;
    }
    return 0;
}

int libvchan_data_ready(libvchan_t *ctrl) {
    pthread_mutex_lock(&ctrl->mutex);
    int result = ring_filled(&ctrl->read_ring);
    pthread_mutex_unlock(&ctrl->mutex);
    return result;
}

int libvchan_buffer_space(libvchan_t *ctrl) {
    pthread_mutex_lock(&ctrl->mutex);
    int result = ring_available(&ctrl->write_ring);
    pthread_mutex_unlock(&ctrl->mutex);
    return result;
}

int libvchan_is_open(libvchan_t *ctrl) {
    pthread_mutex_lock(&ctrl->mutex);
    int result = ctrl->state;
    pthread_mutex_unlock(&ctrl->mutex);
    return result;
}
