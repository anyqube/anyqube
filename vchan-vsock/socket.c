/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Derived from QubesOS/qubes-core-vchan-socket e1da6da (vchan/socket.c); changed for vsock. */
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
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <linux/vm_sockets.h>
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#include <errno.h>
#include <string.h>
#include <time.h>

#include "libvchan.h"
#include "libvchan_private.h"

#define CONNECT_DELAY_MS 100
/* How long a program in a qube keeps trying to reach the host. */
#define CONNECT_TIMEOUT_MS 10000
/* How long libvchan_close() tries to send what is still queued. */
#define FLUSH_TIMEOUT_MS 5000

static void run_server(libvchan_t *ctrl);
static void comm_loop(libvchan_t *ctrl, int socket_fd);
static void change_state(libvchan_t *ctrl, int state);
static void notify_user(libvchan_t *ctrl);
static int is_shutdown(libvchan_t *ctrl);
static long long now_ms(void);

/* ---- the vsock transport ---- */

static int vsock_local_cid(uint32_t *cid) {
    int fd = open("/dev/vsock", O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        perror("open /dev/vsock");
        return -1;
    }
    unsigned int value = 0;
    int ret = ioctl(fd, IOCTL_VM_SOCKETS_GET_LOCAL_CID, &value);
    int saved = errno;
    close(fd);
    if (ret) {
        errno = saved;
        perror("get local CID");
        return -1;
    }
    *cid = value;
    return 0;
}

static int vsock_listen(uint32_t port) {
    int fd = socket(AF_VSOCK, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) {
        perror("socket");
        return -1;
    }
    struct sockaddr_vm addr;
    memset(&addr, 0, sizeof(addr));
    addr.svm_family = AF_VSOCK;
    addr.svm_cid = VMADDR_CID_ANY;
    addr.svm_port = port;
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) || listen(fd, 1)) {
        int saved = errno;
        perror("bind/listen");
        close(fd);
        errno = saved;
        return -1;
    }
    return fd;
}

static int vsock_accept(int listen_fd, uint32_t *peer_cid) {
    struct sockaddr_vm addr;
    socklen_t len = sizeof(addr);
    memset(&addr, 0, sizeof(addr));
    int fd = accept4(listen_fd, (struct sockaddr *)&addr, &len, SOCK_CLOEXEC);
    if (fd < 0)
        return -1;
    /* Do not trust the address unless it is the right kind and size. */
    if (len < sizeof(addr) || addr.svm_family != AF_VSOCK) {
        close(fd);
        errno = ECONNABORTED;
        return -1;
    }
    *peer_cid = addr.svm_cid;
    return fd;
}

static int vsock_connect(uint32_t cid, uint32_t port) {
    int fd = socket(AF_VSOCK, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    struct sockaddr_vm addr;
    memset(&addr, 0, sizeof(addr));
    addr.svm_family = AF_VSOCK;
    addr.svm_cid = cid;
    addr.svm_port = port;
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr))) {
        int saved = errno;
        close(fd);
        errno = saved;
        return -1;
    }
    return fd;
}

const struct libvchan_transport libvchan__vsock_transport = {
    .local_cid = vsock_local_cid,
    .listen = vsock_listen,
    .accept = vsock_accept,
    .connect = vsock_connect,
};

static const struct libvchan_transport *transport = &libvchan__vsock_transport;

void libvchan__set_transport(const struct libvchan_transport *t) {
    transport = t ? t : &libvchan__vsock_transport;
}

const struct libvchan_transport *libvchan__get_transport(void) {
    return transport;
}

/* ---- sockets and fork ---- */

static pthread_mutex_t track_lock = PTHREAD_MUTEX_INITIALIZER;
static libvchan_t *tracked;

static void before_fork(void) { pthread_mutex_lock(&track_lock); }
static void after_fork(void) { pthread_mutex_unlock(&track_lock); }

/* The threads do not exist in the child. All it can do with a vchan is close it. */
static void after_fork_in_child(void) {
    for (libvchan_t *c = tracked; c; c = c->next) {
        if (c->socket_fd >= 0)
            close(c->socket_fd);
        c->socket_fd = -1;
        c->thread_started = 0;
        c->state = VCHAN_DISCONNECTED;
    }
    tracked = NULL;
    pthread_mutex_unlock(&track_lock);
}

static void handle_forks(void) {
    if (pthread_atfork(before_fork, after_fork, after_fork_in_child))
        perror("pthread_atfork");
}

void libvchan__track(libvchan_t *ctrl) {
    static pthread_once_t once = PTHREAD_ONCE_INIT;
    pthread_once(&once, handle_forks);
    pthread_mutex_lock(&track_lock);
    ctrl->next = tracked;
    tracked = ctrl;
    pthread_mutex_unlock(&track_lock);
}

/* Call with track_lock held. */
static void replace_socket(libvchan_t *ctrl, int fd) {
    if (ctrl->socket_fd >= 0 && close(ctrl->socket_fd))
        perror("close socket");
    ctrl->socket_fd = fd;
}

void libvchan__set_socket(libvchan_t *ctrl, int fd) {
    int saved = errno;
    pthread_mutex_lock(&track_lock);
    replace_socket(ctrl, fd);
    pthread_mutex_unlock(&track_lock);
    errno = saved;
}

void libvchan__untrack(libvchan_t *ctrl) {
    pthread_mutex_lock(&track_lock);
    replace_socket(ctrl, -1);
    for (libvchan_t **p = &tracked; *p; p = &(*p)->next) {
        if (*p == ctrl) {
            *p = ctrl->next;
            break;
        }
    }
    pthread_mutex_unlock(&track_lock);
}

/* ---- connection set-up ---- */

static int block_signals(void) {
    sigset_t set;
    sigfillset(&set);
    if (pthread_sigmask(SIG_BLOCK, &set, NULL)) {
        perror("pthread_sigmask");
        return -1;
    }
    return 0;
}

void *libvchan__server(void *arg) {
    if (block_signals())
        return NULL;

    libvchan_t *ctrl = arg;
    run_server(ctrl);
    return NULL;
}

void *libvchan__client(void *arg) {
    if (block_signals())
        return NULL;

    libvchan_t *ctrl = arg;
    comm_loop(ctrl, ctrl->socket_fd);
    change_state(ctrl, VCHAN_DISCONNECTED);
    return NULL;
}

void *libvchan__connector(void *arg) {
    if (block_signals())
        return NULL;

    libvchan_t *ctrl = arg;
    int fd = libvchan__connect(ctrl);

    /* A fork between connect and here still copies the socket. */
    libvchan__set_socket(ctrl, fd);
    pthread_mutex_lock(&ctrl->mutex);
    ctrl->state = fd < 0 ? VCHAN_DISCONNECTED : VCHAN_CONNECTED;
    ctrl->connect_result = fd < 0 ? -1 : 1;
    uint8_t byte = 0;
    if (write(ctrl->connect_notify_fd, &byte, 1) != 1)
        perror("write watch pipe");
    notify_user(ctrl);
    pthread_mutex_unlock(&ctrl->mutex);

    if (fd >= 0) {
        comm_loop(ctrl, fd);
        change_state(ctrl, VCHAN_DISCONNECTED);
    }
    return NULL;
}

int libvchan__connect(libvchan_t *ctrl) {
    struct timespec ts;
    ts.tv_sec = 0;
    ts.tv_nsec = CONNECT_DELAY_MS * 1000 * 1000;
    long long deadline = now_ms() + CONNECT_TIMEOUT_MS;

    while (!is_shutdown(ctrl)) {
        int fd = transport->connect(ctrl->connect_cid, ctrl->connect_port);
        if (fd >= 0) {
            if (fcntl(fd, F_SETFL, O_NONBLOCK)) {
                perror("fcntl socket");
                close(fd);
                return -1;
            }
            return fd;
        }
        /* The server may not be listening, or the qube not running, yet. */
        if (errno != ECONNRESET && errno != ECONNREFUSED && errno != ENOENT &&
            errno != ETIMEDOUT && errno != EINTR && errno != ENODEV) {
            perror("connect");
            return -1;
        }
        /* Only a program in a qube connects to the host. The host has no limit,
         * because a qube may start slowly. */
        if (ctrl->connect_cid == VCHAN_HOST_CID && now_ms() >= deadline) {
            errno = ETIMEDOUT;
            return -1;
        }
        nanosleep(&ts, NULL);
    }
    errno = ECANCELED;
    return -1;
}

static long long now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static int is_shutdown(libvchan_t *ctrl) {
    pthread_mutex_lock(&ctrl->mutex);
    int done = ctrl->shutdown;
    pthread_mutex_unlock(&ctrl->mutex);
    return done;
}

static void run_server(libvchan_t *ctrl) {
    int server_fd = ctrl->socket_fd;
    int socket_fd = -1;
    struct pollfd fds[1];

    fds[0].fd = server_fd;
    fds[0].events = POLLIN;
    while (socket_fd < 0) {
        if (poll(fds, 1, CONNECT_DELAY_MS) < 0 && errno != EINTR) {
            perror("poll server_fd");
            return;
        }
        if (is_shutdown(ctrl))
            return;
        if (!(fds[0].revents & POLLIN))
            continue;

        uint32_t peer = 0;
        pthread_mutex_lock(&track_lock); /* no fork before the socket is known */
        int fd = transport->accept(server_fd, &peer);
        /* Only the one peer this port belongs to may connect. */
        if (fd >= 0 && peer != ctrl->peer_cid)
            close(fd);
        else if (fd >= 0) {
            /* One peer per vchan: this stops listening, so the port is free again. */
            replace_socket(ctrl, fd);
            socket_fd = fd;
        }
        pthread_mutex_unlock(&track_lock);
        if (fd < 0) {
            if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK &&
                errno != ECONNABORTED)
                perror("accept");
        }
    }

    if (fcntl(socket_fd, F_SETFL, O_NONBLOCK)) {
        perror("fcntl socket");
        libvchan__set_socket(ctrl, -1);
        change_state(ctrl, VCHAN_DISCONNECTED);
        return;
    }

    change_state(ctrl, VCHAN_CONNECTED);
    comm_loop(ctrl, socket_fd);
    change_state(ctrl, VCHAN_DISCONNECTED);

    libvchan__set_socket(ctrl, -1);
}

/* Wake anyone waiting in libvchan_wait or select. Call with the mutex held. */
static void notify_user(libvchan_t *ctrl) {
    uint8_t byte = 0;
    /* A full pipe already holds a wake-up, so EAGAIN is fine. */
    if (write(ctrl->socket_event_pipe[1], &byte, 1) != 1 &&
        errno != EAGAIN && errno != EWOULDBLOCK)
        perror("write");
}

static void comm_loop(libvchan_t *ctrl, int socket_fd) {
    struct pollfd fds[2];
    fds[0].fd = socket_fd;
    fds[1].fd = ctrl->user_event_pipe[0];
    fds[1].events = POLLIN;
    int done = 0;
    int shutdown = 0;
    long long deadline = 0; /* set once libvchan_close() is waiting */
    while (!done) {
        pthread_mutex_lock(&ctrl->mutex);
        fds[0].events = 0;
        if (ring_available(&ctrl->read_ring) > 0)
            fds[0].events |= POLLIN;
        if (ring_filled(&ctrl->write_ring) > 0)
            fds[0].events |= POLLOUT;
        if (ctrl->shutdown && !deadline)
            deadline = now_ms() + FLUSH_TIMEOUT_MS;
        pthread_mutex_unlock(&ctrl->mutex);

        int timeout = -1;
        if (deadline) {
            long long left = deadline - now_ms();
            if (left <= 0)
                break; /* the peer is not reading: drop the rest */
            timeout = (int)left;
        }

        /* With no events wanted, poll would still report POLLHUP over and
         * over; ignore the socket until the user makes room. */
        int saved_fd = fds[0].fd;
        if (!fds[0].events)
            fds[0].fd = -1;
        int ret = poll(fds, 2, timeout);
        fds[0].fd = saved_fd;
        if (ret < 0 && errno != EINTR) {
            perror("poll comm_loop");
            return;
        }
        if (ret < 0) {
            fds[0].revents = fds[1].revents = 0;
        }

        pthread_mutex_lock(&ctrl->mutex);
        shutdown = ctrl->shutdown;

        if (fds[1].revents & POLLIN) {
            libvchan__drain_pipe(ctrl->user_event_pipe[0]);
        }

        int notify = 0;

        // Read from socket into read_ring
        if (fds[0].revents & (POLLIN | POLLHUP | POLLERR)) {
            int size = ring_available(&ctrl->read_ring);
            if (size > 0) {
                ssize_t count = read(
                    socket_fd, ring_tail(&ctrl->read_ring), size);
                if (count == 0) {
                    done = 1;
                } else if (count < 0) {
                    count = 0;
                    if (errno != EAGAIN && errno != EWOULDBLOCK &&
                        errno != EINTR)
                        done = 1; /* reset or any other error: peer is gone */
                } else
                    notify = 1;
                ring_advance_tail(&ctrl->read_ring, count);
            }
        }

        if (!done && (fds[0].revents & (POLLOUT | POLLERR | POLLHUP))) {
            // Write from write_ring into socket
            int size = ring_filled(&ctrl->write_ring);
            if (size > 0) {
                ssize_t count = write(
                    socket_fd, ring_head(&ctrl->write_ring), size);
                if (count < 0) {
                    count = 0;
                    if (errno != EAGAIN && errno != EWOULDBLOCK &&
                        errno != EINTR) {
                        /* Nothing more can be sent. Drop what is queued, but
                         * keep reading until end of file. */
                        ctrl->write_closed = 1;
                        count = size;
                        notify = 1;
                    }
                } else if (count > 0)
                    notify = 1;
                ring_advance_head(&ctrl->write_ring, count);
            }
        }

        if (notify)
            notify_user(ctrl);

        // When shutting down, attempt to flush all data first.
        if (shutdown && ring_filled(&ctrl->write_ring) == 0) {
            done = 1;
        }

        pthread_mutex_unlock(&ctrl->mutex);
    }
}

void change_state(libvchan_t *ctrl, int state) {
    pthread_mutex_lock(&ctrl->mutex);
    ctrl->state = state;
    notify_user(ctrl);
    pthread_mutex_unlock(&ctrl->mutex);
}
