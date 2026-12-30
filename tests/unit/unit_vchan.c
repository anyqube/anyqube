/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Unit tests for vchan-vsock. A transport on local sockets stands in for vsock,
 * so the tests run without a VM. The address maths and the peer check are the
 * library's own. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "libvchan.h"
#include "libvchan_private.h"

#define CHECK(x) do { if (!(x)) { \
    fprintf(stderr, "failed: %s, line %d\n", #x, __LINE__); exit(1); } } while (0)

#define QUBE 4242u
#define PORT 111

static char dir[] = "/tmp/unit_vchan.XXXXXX";
static uint32_t fake_local = QUBE;
static uint32_t fake_peer = QUBE;
static uint32_t last_listen_port, last_connect_cid, last_connect_port;
static _Atomic int connect_error; /* when set, every connect fails with it */

static void path_for(uint32_t port, struct sockaddr_un *a)
{
    memset(a, 0, sizeof(*a));
    a->sun_family = AF_UNIX;
    snprintf(a->sun_path, sizeof(a->sun_path), "%s/p%u", dir, port);
}

static int t_local_cid(uint32_t *cid) { *cid = fake_local; return 0; }

static int t_listen(uint32_t port)
{
    struct sockaddr_un a;
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    path_for(port, &a);
    last_listen_port = port;
    unlink(a.sun_path);
    if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 4)) {
        close(fd);
        return -1;
    }
    return fd;
}

static int t_accept(int fd, uint32_t *peer)
{
    int c = accept4(fd, NULL, NULL, SOCK_CLOEXEC);
    *peer = fake_peer;
    return c;
}

static int t_connect(uint32_t cid, uint32_t port)
{
    struct sockaddr_un a;
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    path_for(port, &a);
    last_connect_cid = cid;
    last_connect_port = port;
    int error = connect_error; /* read once: a test may reset it at any moment */
    if (error) {
        close(fd);
        errno = error;
        return -1;
    }
    if (connect(fd, (struct sockaddr *)&a, sizeof(a))) {
        int e = errno;
        close(fd);
        errno = e;
        return -1;
    }
    return fd;
}

static const struct libvchan_transport fake = {
    t_local_cid, t_listen, t_accept, t_connect,
};

static void wait_state(libvchan_t *c, int state)
{
    for (int i = 0; i < 500 && libvchan_is_open(c) != state; i++)
        usleep(10000);
    CHECK(libvchan_is_open(c) == state);
}

/* The host serves one qube; the qube connects. Both ends return. */
static void pair_host_listens(libvchan_t **host, libvchan_t **qube,
                              size_t host_ring)
{
    fake_local = 2;
    *host = libvchan_server_init(QUBE, PORT, host_ring, host_ring);
    CHECK(*host);
    CHECK(last_listen_port == ((QUBE << 16) | PORT));
    CHECK(libvchan_is_open(*host) == VCHAN_WAITING);
    fake_local = QUBE;
    fake_peer = QUBE; /* the host sees the qube's CID when it accepts */
    *qube = libvchan_client_init(0, PORT);
    CHECK(*qube);
    CHECK(last_connect_cid == 2 && last_connect_port == ((QUBE << 16) | PORT));
    wait_state(*host, VCHAN_CONNECTED);
}

static void test_connect_both_ways(void)
{
    libvchan_t *host, *qube;
    char buf[16];

    pair_host_listens(&host, &qube, 4096);
    CHECK(libvchan_send(qube, "hello", 5) == 5);
    CHECK(libvchan_recv(host, buf, 5) == 5 && !memcmp(buf, "hello", 5));
    CHECK(libvchan_write(host, "world!", 6) == 6);
    CHECK(libvchan_recv(qube, buf, 6) == 6 && !memcmp(buf, "world!", 6));
    libvchan_close(qube);
    libvchan_close(host);

    /* Qube listens, host connects: port is 65536 + vchan port. */
    fake_local = QUBE;
    fake_peer = 2;
    qube = libvchan_server_init(0, 512, 4096, 4096);
    CHECK(qube);
    CHECK(last_listen_port == 65536 + 512);
    fake_local = 2;
    host = libvchan_client_init(QUBE, 512);
    CHECK(host);
    CHECK(last_connect_cid == QUBE && last_connect_port == 65536 + 512);
    wait_state(qube, VCHAN_CONNECTED);
    CHECK(libvchan_send(host, "ping", 4) == 4);
    CHECK(libvchan_recv(qube, buf, 4) == 4 && !memcmp(buf, "ping", 4));
    libvchan_close(host);
    libvchan_close(qube);
}

static void test_bad_addresses(void)
{
    fake_local = QUBE;
    CHECK(!libvchan_client_init(5, PORT) && errno == EINVAL); /* not the host */
    CHECK(!libvchan_client_init(0, 0) && errno == EINVAL);
    CHECK(!libvchan_client_init(0, 65536) && errno == EINVAL);
    CHECK(!libvchan_server_init(0, -1, 4096, 4096) && errno == EINVAL);
    fake_local = 2;
    CHECK(!libvchan_server_init(0, PORT, 4096, 4096) && errno == EINVAL);
    CHECK(!libvchan_server_init(2, PORT, 4096, 4096) && errno == EINVAL);
    CHECK(!libvchan_server_init(65536, PORT, 4096, 4096) && errno == EINVAL);
    CHECK(!libvchan_server_init(QUBE, PORT, (size_t)1 << 40, 4096) &&
          errno == EINVAL);
    fake_local = 7000000; /* no CID of a qube or of the host */
    CHECK(!libvchan_client_init(0, PORT) && errno == EINVAL);
}

static void test_reconnect(void)
{
    libvchan_t *host, *qube;
    char c;

    for (int round = 0; round < 3; round++) {
        pair_host_listens(&host, &qube, 4096);
        CHECK(libvchan_send(qube, "x", 1) == 1);
        CHECK(libvchan_recv(host, &c, 1) == 1 && c == 'x');
        libvchan_close(qube);
        wait_state(host, VCHAN_DISCONNECTED);
        libvchan_close(host);
    }
}

struct late { libvchan_t *host; };

static void *late_host(void *arg)
{
    struct late *l = arg;
    usleep(300000);
    fake_local = 2; /* only read inside init, before the client resumes */
    l->host = libvchan_server_init(QUBE, PORT, 4096, 4096);
    return NULL;
}

static void test_client_waits_for_server(void)
{
    struct late l = { 0 };
    pthread_t t;
    fake_local = QUBE;
    /* local_cid is read before connecting, so fix the role first: the thread
     * changes fake_local only after the client has resolved its address. */
    pthread_create(&t, NULL, late_host, &l);
    libvchan_t *qube = libvchan_client_init(0, PORT);
    pthread_join(t, NULL);
    CHECK(qube && l.host);
    wait_state(l.host, VCHAN_CONNECTED);
    CHECK(libvchan_send(qube, "ok", 2) == 2);
    char b[2];
    CHECK(libvchan_recv(l.host, b, 2) == 2);
    libvchan_close(qube);
    libvchan_close(l.host);
}

static void test_full_buffers(void)
{
    libvchan_t *host, *qube;
    static char big[1 << 20], got[1 << 20];

    pair_host_listens(&host, &qube, 4096);
    libvchan_set_blocking(qube, false);
    memset(big, 'a', sizeof(big));

    /* Nobody reads on the host, so everything that fits is queued and then
     * the socket and both rings fill up. */
    int total = 0, n;
    while ((n = libvchan_write(qube, big, sizeof(big))) > 0)
        total += n, usleep(1000);
    CHECK(n == 0);
    CHECK(total > 0 && total < (int)sizeof(big) * 4);
    CHECK(libvchan_buffer_space(qube) == 0);
    CHECK(libvchan_send(qube, "z", 1) == 0); /* would have to wait */
    CHECK(libvchan_write(qube, "z", 1) == 0);

    /* Reading on the host makes room again. */
    int read_total = 0;
    while (read_total < total) {
        n = libvchan_read(host, got, sizeof(got));
        CHECK(n > 0);
        for (int i = 0; i < n; i++)
            CHECK(got[i] == 'a');
        read_total += n;
    }
    for (int i = 0; i < 500 && libvchan_buffer_space(qube) == 0; i++)
        usleep(1000);
    CHECK(libvchan_buffer_space(qube) > 0);
    CHECK(libvchan_send(qube, "z", 1) == 1);

    /* Non-blocking read with nothing to read, and recv of more than is there. */
    libvchan_set_blocking(host, false);
    CHECK(libvchan_recv(host, got, 2) == 0);
    CHECK(libvchan_send(host, big, sizeof(big)) == 0); /* more than the ring */
    for (int i = 0; i < 500 && libvchan_data_ready(host) == 0; i++)
        usleep(1000);
    CHECK(libvchan_read(host, got, 10) == 1 && got[0] == 'z');
    CHECK(libvchan_read(host, got, 10) == 0);
    libvchan_close(qube);
    libvchan_close(host);
}

struct blast { libvchan_t *c; size_t len; };

static void *blast_thread(void *arg)
{
    struct blast *b = arg;
    unsigned char chunk[10000];
    size_t sent = 0;
    unsigned char v = 0;
    while (sent < b->len) {
        size_t n = b->len - sent < sizeof(chunk) ? b->len - sent : sizeof(chunk);
        for (size_t i = 0; i < n; i++)
            chunk[i] = v++;
        if (libvchan_send(b->c, chunk, n) != (int)n)
            abort();
        sent += n;
    }
    return NULL;
}

static void test_blocking_transfer_bigger_than_ring(void)
{
    libvchan_t *host, *qube;
    pair_host_listens(&host, &qube, 4096);
    struct blast b = { qube, 3u << 20 };
    pthread_t t;
    pthread_create(&t, NULL, blast_thread, &b);

    unsigned char buf[7777], v = 0;
    size_t got = 0;
    while (got < b.len) {
        int n = libvchan_read(host, buf, sizeof(buf));
        CHECK(n > 0);
        for (int i = 0; i < n; i++)
            CHECK(buf[i] == v++);
        got += (size_t)n;
    }
    pthread_join(t, NULL);
    libvchan_close(qube);
    libvchan_close(host);
}

static void *closer(void *arg)
{
    usleep(200000);
    libvchan_close(arg);
    return NULL;
}

static void test_peer_disappears(void)
{
    libvchan_t *host, *qube;
    char buf[32];

    /* Data sent before the peer left can still be read; then reads fail. */
    pair_host_listens(&host, &qube, 4096);
    CHECK(libvchan_send(qube, "last words", 10) == 10);
    libvchan_close(qube); /* flushes before closing */
    wait_state(host, VCHAN_DISCONNECTED);
    CHECK(libvchan_data_ready(host) == 10);
    CHECK(libvchan_recv(host, buf, 10) == 10 && !memcmp(buf, "last words", 10));
    CHECK(libvchan_read(host, buf, 1) == -1);
    CHECK(libvchan_recv(host, buf, 1) == -1);
    CHECK(libvchan_write(host, "x", 1) == -1);
    CHECK(libvchan_send(host, "x", 1) == -1);
    libvchan_set_blocking(host, false);
    CHECK(libvchan_read(host, buf, 1) == -1);
    libvchan_close(host);

    /* A blocked reader is woken when the peer goes away. */
    pair_host_listens(&host, &qube, 4096);
    pthread_t t;
    pthread_create(&t, NULL, closer, qube);
    CHECK(libvchan_recv(host, buf, 10) == -1);
    pthread_join(t, NULL);
    CHECK(libvchan_is_open(host) == VCHAN_DISCONNECTED);
    libvchan_close(host);

    /* The same with a full read ring: the thread must not spin or hang. */
    pair_host_listens(&host, &qube, 4096);
    static char fill[4096 * 64];
    memset(fill, 'f', sizeof(fill));
    libvchan_set_blocking(qube, false);
    libvchan_write(qube, fill, sizeof(fill));
    usleep(100000);
    libvchan_close(qube);
    usleep(100000);
    libvchan_close(host); /* must return */
}

/* The peer sends part of what a blocking recv wants, then leaves. The recv
 * fails, but the bytes that arrived must stay readable. */
static void test_data_survives_failed_recv(void)
{
    libvchan_t *host, *qube;
    char buf[16];

    pair_host_listens(&host, &qube, 4096);
    CHECK(libvchan_send(qube, "12345", 5) == 5);
    pthread_t t;
    pthread_create(&t, NULL, closer, qube); /* leaves after 200 ms */
    CHECK(libvchan_recv(host, buf, 10) == -1);
    pthread_join(t, NULL);
    CHECK(libvchan_data_ready(host) == 5);
    CHECK(libvchan_recv(host, buf, 5) == 5 && !memcmp(buf, "12345", 5));
    CHECK(libvchan_recv(host, buf, 1) == -1);
    libvchan_close(host);
}

static void test_wrong_cid_is_refused(void)
{
    char b;

    fake_local = 2;
    libvchan_t *host = libvchan_server_init(QUBE, PORT, 4096, 4096);
    CHECK(host);

    /* Another CID connects to the port. It is closed at once and the host
     * keeps waiting for the right one. */
    fake_local = QUBE;
    fake_peer = QUBE + 1;
    libvchan_t *wrong = libvchan_client_init(0, PORT);
    CHECK(wrong);
    wait_state(wrong, VCHAN_DISCONNECTED);
    CHECK(libvchan_send(wrong, "x", 1) == -1);
    CHECK(libvchan_is_open(host) == VCHAN_WAITING);
    libvchan_close(wrong);

    /* A qube must not be able to look like the host either. */
    fake_peer = 2;
    wrong = libvchan_client_init(0, PORT);
    CHECK(wrong);
    wait_state(wrong, VCHAN_DISCONNECTED);
    CHECK(libvchan_is_open(host) == VCHAN_WAITING);
    libvchan_close(wrong);

    fake_peer = QUBE;
    libvchan_t *right = libvchan_client_init(0, PORT);
    CHECK(right);
    wait_state(host, VCHAN_CONNECTED);
    CHECK(libvchan_send(right, "y", 1) == 1);
    CHECK(libvchan_recv(host, &b, 1) == 1 && b == 'y');
    libvchan_close(right);
    libvchan_close(host);

    /* In a qube, only CID 2 may connect. */
    fake_local = QUBE;
    libvchan_t *qube = libvchan_server_init(0, 512, 4096, 4096);
    CHECK(qube);
    fake_local = 2;
    fake_peer = 9; /* some other qube */
    libvchan_t *other = libvchan_client_init(QUBE, 512);
    CHECK(other);
    wait_state(other, VCHAN_DISCONNECTED);
    CHECK(libvchan_is_open(qube) == VCHAN_WAITING);
    libvchan_close(other);
    fake_peer = 2;
    libvchan_t *hostc = libvchan_client_init(QUBE, 512);
    CHECK(hostc);
    wait_state(qube, VCHAN_CONNECTED);
    libvchan_close(hostc);
    libvchan_close(qube);
}

static void test_close_while_waiting(void)
{
    fake_local = 2;
    libvchan_t *host = libvchan_server_init(QUBE, PORT, 4096, 4096);
    CHECK(host);
    libvchan_close(host); /* nobody ever connected */
    libvchan_close(NULL);
}

/* The peer sends and leaves while we still have something to say. */
static void test_receive_after_write_error(void)
{
    libvchan_t *host, *qube;
    static char data[60000], got[60000];

    for (size_t i = 0; i < sizeof(data); i++)
        data[i] = (char)(i % 251);
    pair_host_listens(&host, &qube, 4096);
    CHECK(libvchan_send(qube, data, sizeof(data)) == sizeof(data));
    libvchan_close(qube);
    usleep(100000);
    CHECK(libvchan_write(host, "x", 1) == 1); /* queued; sending it fails */
    usleep(100000);
    CHECK(libvchan_recv(host, got, sizeof(got)) == sizeof(got));
    CHECK(!memcmp(data, got, sizeof(got)));
    wait_state(host, VCHAN_DISCONNECTED);
    CHECK(libvchan_write(host, "x", 1) == -1);
    libvchan_close(host);
}

/* The peer stays connected but never reads. */
static void test_close_is_bounded(void)
{
    libvchan_t *host, *qube;
    static char big[1 << 20];

    pair_host_listens(&host, &qube, 4096);
    libvchan_set_blocking(host, false);
    while (libvchan_write(host, big, sizeof(big)) > 0)
        usleep(1000);
    time_t start = time(NULL);
    alarm(30);
    libvchan_close(host);
    alarm(120);
    CHECK(time(NULL) - start <= 10);
    libvchan_close(qube);
}

static int readable(int fd, int timeout_ms)
{
    struct pollfd p = { .fd = fd, .events = POLLIN };
    return poll(&p, 1, timeout_ms) == 1;
}

static void *close_later(void *qube)
{
    usleep(200000);
    libvchan_close(qube);
    return NULL;
}

static void test_disconnect_is_signalled_once(void)
{
    libvchan_t *host, *qube;
    char buf[4];

    pair_host_listens(&host, &qube, 4096);
    CHECK(libvchan_send(qube, "datamore", 8) == 8);
    libvchan_close(qube);
    wait_state(host, VCHAN_DISCONNECTED);
    /* Reading does not use up the signal. */
    CHECK(libvchan_recv(host, buf, 4) == 4);
    CHECK(readable(libvchan_fd_for_select(host), 1000));
    CHECK(libvchan_wait(host) == 0);
    CHECK(!readable(libvchan_fd_for_select(host), 100));
    CHECK(libvchan_recv(host, buf, 4) == 4 && !memcmp(buf, "more", 4));
    CHECK(!readable(libvchan_fd_for_select(host), 100));
    /* A program that keeps waiting neither hangs nor spins. */
    struct timespec before, after;
    alarm(10);
    clock_gettime(CLOCK_MONOTONIC, &before);
    for (int i = 0; i < 5; i++)
        CHECK(libvchan_wait(host) == 0);
    clock_gettime(CLOCK_MONOTONIC, &after);
    CHECK(after.tv_sec - before.tv_sec + (after.tv_nsec - before.tv_nsec) / 1e9 > 0.4);
    CHECK(libvchan_recv(host, buf, 4) == -1 && errno == EPIPE);
    alarm(120);
    libvchan_close(host);
}

/* A blocking recv that is waiting when the peer leaves keeps the signal too. */
static void test_blocked_recv_keeps_disconnect(void)
{
    libvchan_t *host, *qube;
    char buf[4];

    pair_host_listens(&host, &qube, 4096);
    pthread_t t;
    pthread_create(&t, NULL, close_later, qube);
    CHECK(libvchan_recv(host, buf, 4) == -1 && errno == EPIPE);
    pthread_join(t, NULL);
    CHECK(readable(libvchan_fd_for_select(host), 1000));
    libvchan_close(host);
}

/* A process with a vchan forks a child and is killed. The child lives on, but the
 * peer must see the disconnect. The process is an async client, a client, a server. */
static void test_fork_does_not_keep_connection(void)
{
    for (int kind = 0; kind < 3; kind++) {
        int async = kind == 0, server = kind == 2;
        EVTCHN watch;
        pid_t child;
        libvchan_t *peer = NULL;
        fake_local = server ? QUBE : 2;
        fake_peer = server ? 2 : QUBE;
        if (!server)
            CHECK(peer = libvchan_server_init(QUBE, 600, 4096, 4096));
        pid_t owner = fork();
        CHECK(owner >= 0);
        if (!owner) {
            fake_local = QUBE;
            libvchan_t *c = server ? libvchan_server_init(0, 600, 4096, 4096)
                          : async ? libvchan_client_init_async(0, 600, &watch)
                                   : libvchan_client_init(0, 600);
            CHECK(c);
            wait_state(c, VCHAN_CONNECTED);
            CHECK(!async || libvchan_client_init_async_finish(c, true) == 0);
            child = fork();
            if (!child)
                for (;;)
                    pause();
            CHECK(libvchan_send(c, &child, sizeof(child)) == sizeof(child));
            for (;;)
                pause();
        }
        fake_local = 2;
        if (server)
            CHECK(peer = libvchan_client_init(QUBE, 600));
        CHECK(libvchan_recv(peer, &child, sizeof(child)) == sizeof(child));
        CHECK(libvchan_is_open(peer) == VCHAN_CONNECTED);
        CHECK(!kill(owner, SIGKILL) && waitpid(owner, NULL, 0) == owner);
        for (int i = 0; i < 100 && libvchan_is_open(peer) != VCHAN_DISCONNECTED; i++)
            usleep(10000);
        int state = libvchan_is_open(peer);
        CHECK(!kill(child, SIGKILL)); /* it was still running */
        CHECK(state == VCHAN_DISCONNECTED);
        libvchan_close(peer);
    }
}

static void test_async_connect(void)
{
    EVTCHN watch = -1;
    char b[2];

    /* Nobody is listening yet: the call returns and the watch stays quiet. */
    fake_local = QUBE;
    fake_peer = QUBE;
    alarm(30);
    libvchan_t *qube = libvchan_client_init_async(0, PORT + 1, &watch);
    CHECK(qube);
    CHECK(!readable(watch, 300));
    CHECK(libvchan_client_init_async_finish(qube, true) == 1);

    fake_local = 2;
    libvchan_t *host = libvchan_server_init(QUBE, PORT + 1, 4096, 4096);
    CHECK(host);
    CHECK(readable(watch, 5000));
    CHECK(libvchan_client_init_async_finish(qube, true) == 0);
    CHECK(libvchan_send(qube, "ok", 2) == 2);
    CHECK(libvchan_recv(host, b, 2) == 2);
    libvchan_close(qube);
    libvchan_close(host);

    /* Closing cancels a connection that is still being tried. */
    fake_local = QUBE;
    qube = libvchan_client_init_async(0, PORT + 2, &watch);
    CHECK(qube);
    usleep(200000);
    libvchan_close(qube);

    /* A connection that cannot succeed is reported. */
    connect_error = EACCES;
    qube = libvchan_client_init_async(0, PORT + 2, &watch);
    CHECK(qube);
    CHECK(readable(watch, 5000));
    CHECK(libvchan_client_init_async_finish(qube, true) == -1);
    libvchan_close(qube);
    connect_error = 0;
    alarm(120);
}

/* Connecting to a qube that is not running yet fails with ENODEV. */
static void test_client_waits_for_qube(void)
{
    EVTCHN watch = -1;

    fake_local = QUBE;
    fake_peer = 2;
    libvchan_t *qube = libvchan_server_init(0, 513, 4096, 4096);
    CHECK(qube);
    connect_error = ENODEV;
    fake_local = 2;
    alarm(30);
    libvchan_t *host = libvchan_client_init_async(QUBE, 513, &watch);
    CHECK(host);
    CHECK(!readable(watch, 300));
    connect_error = 0; /* the qube has booted */
    CHECK(readable(watch, 5000));
    CHECK(libvchan_client_init_async_finish(host, true) == 0);
    wait_state(qube, VCHAN_CONNECTED);
    libvchan_close(host);
    libvchan_close(qube);
    alarm(120);
}

static int open_fds(void)
{
    int n = 0;
    DIR *d = opendir("/proc/self/fd");
    CHECK(d);
    while (readdir(d))
        n++;
    closedir(d);
    return n;
}

static void *much_later_host(void *arg)
{
    struct late *l = arg;
    sleep(5);
    fake_local = 2; /* the clients have resolved their addresses by now */
    l->host = libvchan_server_init(QUBE, PORT + 4, 4096, 4096);
    return NULL;
}

/* A qube gives up after 10 seconds, the host does not. All at the same time. */
static void test_only_a_qube_gives_up(void)
{
    EVTCHN host_watch, watch, late_watch;
    struct late l = { 0 };
    struct timespec from, to;
    pthread_t t;
    int fds = open_fds();

    alarm(30);
    fake_peer = QUBE;
    fake_local = 2;
    libvchan_t *host = libvchan_client_init_async(QUBE, 514, &host_watch);
    fake_local = QUBE;
    libvchan_t *qube = libvchan_client_init_async(0, PORT + 3, &watch);
    libvchan_t *early = libvchan_client_init_async(0, PORT + 4, &late_watch);
    CHECK(host && qube && early);
    CHECK(!pthread_create(&t, NULL, much_later_host, &l));

    clock_gettime(CLOCK_MONOTONIC, &from);
    CHECK(!libvchan_client_init(0, PORT + 3) && errno == ETIMEDOUT);
    clock_gettime(CLOCK_MONOTONIC, &to);
    double took = (double)(to.tv_sec - from.tv_sec) +
                  (double)(to.tv_nsec - from.tv_nsec) / 1e9;
    CHECK(took > 9.5 && took < 12.5);
    CHECK(readable(watch, 2000));
    CHECK(libvchan_client_init_async_finish(qube, true) == -1);
    libvchan_close(qube);

    /* A host program that started after 5 seconds was reached. */
    pthread_join(t, NULL);
    CHECK(l.host && libvchan_client_init_async_finish(early, true) == 0);
    wait_state(l.host, VCHAN_CONNECTED);
    libvchan_close(early);
    libvchan_close(l.host);

    /* The host is still trying, and reaches a qube that starts now. */
    CHECK(!readable(host_watch, 300));
    CHECK(libvchan_client_init_async_finish(host, true) == 1);
    fake_local = QUBE;
    fake_peer = 2;
    qube = libvchan_server_init(0, 514, 4096, 4096);
    CHECK(qube && readable(host_watch, 5000));
    CHECK(libvchan_client_init_async_finish(host, true) == 0);
    libvchan_close(host);
    libvchan_close(qube);
    CHECK(open_fds() == fds);
    alarm(120);
}

static void test_address_scheme(void)
{
    CHECK(libvchan__host_port(3, 111) == 196719);
    CHECK(libvchan__host_port(3, 111) != libvchan__host_port(4, 111));
    CHECK(libvchan__host_port(2, 111) == 0);
    CHECK(libvchan__host_port(65536, 111) == 0);
    CHECK(libvchan__host_port(3, 0) == 0);
    CHECK(libvchan__host_port(3, 65536) == 0);
    CHECK(libvchan__qube_port(512) == 65536 + 512);
    CHECK(libvchan__qube_port(0) == 0);
    CHECK(libvchan__qube_port(65536) == 0);
}

int main(void)
{
    signal(SIGALRM, SIG_DFL);
    alarm(120); /* a hang is a failure */
    CHECK(mkdtemp(dir));
    libvchan__set_transport(&fake);

    test_address_scheme();
    test_bad_addresses();
    test_connect_both_ways();
    test_reconnect();
    test_client_waits_for_server();
    test_full_buffers();
    test_blocking_transfer_bigger_than_ring();
    test_peer_disappears();
    test_data_survives_failed_recv();
    test_wrong_cid_is_refused();
    test_close_while_waiting();
    test_receive_after_write_error();
    test_close_is_bounded();
    test_disconnect_is_signalled_once();
    test_blocked_recv_keeps_disconnect();
    test_fork_does_not_keep_connection();
    test_async_connect();
    test_client_waits_for_qube();
    test_only_a_qube_gives_up();

    char cmd[64];
    snprintf(cmd, sizeof(cmd), "rm -rf %s", dir);
    if (system(cmd))
        return 1;
    puts("unit_vchan: ok");
    return 0;
}
