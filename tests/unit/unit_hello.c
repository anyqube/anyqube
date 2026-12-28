/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <sys/socket.h>
#include "hello.h"

#define CHECK(x) do { if (!(x)) { \
    fprintf(stderr, "failed: %s, line %d\n", #x, __LINE__); return 1; } } while (0)

static int hello_with_reply(const char *reply)
{
    int s[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, s) ||
        write(s[1], reply, strlen(reply)) != (ssize_t)strlen(reply) ||
        shutdown(s[1], SHUT_WR))
        return -2;
    int ret = say_hello(s[0], 4242);
    close(s[0]);
    close(s[1]);
    return ret;
}

int main(void)
{
    CHECK(host_port(3, 111) == 196719);
    CHECK(host_port(3, 111) != host_port(4, 111));
    CHECK(host_port(2, 111) == 0);
    CHECK(host_port(0x10000, 111) == 0);
    CHECK(host_port(3, 0x10000) == 0);
    CHECK(hello_with_reply("anyqube-welcome 4242\n") == 0);
    CHECK(hello_with_reply("anyqube-welcome 4243\n") == -1);
    CHECK(hello_with_reply("anyqube") == -1);
    puts("unit_hello: ok");
    return 0;
}
