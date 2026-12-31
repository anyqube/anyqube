/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Opens one window in the tiny VM, as the GUI agent of Qubes OS does, and prints the type of each
 * message from qubes-guid. Started by guest.c with the name of the qube. "silent" opens none,
 * and "brief" ends when qubes-guid has connected. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "libvchan.h"

#define WIDTH 200
#define HEIGHT 100
#define PAGES ((WIDTH * HEIGHT * 4 + 4095) / 4096)
#define PICTURE 0x20a060
#define MAP_SIZE (2 << 20) /* /dev/dax0.0 allows no smaller piece */
/* From qubes-gui-protocol.h. */
enum { CREATE = 130, MAP = 132, SHMIMAGE = 136, CLIPBOARD_DATA = 140, TITLE = 141, DUMP = 147 };

static libvchan_t *host;

static int move(int (*how)(libvchan_t *, void *, size_t), void *data, size_t size)
{
    for (size_t done = 0; done < size;) {
        int count = how(host, (char *)data + done, size - done);
        if (count <= 0)
            return -1;
        done += (size_t)count;
    }
    return 0;
}

static int put(libvchan_t *to, void *data, size_t size)
{
    return libvchan_write(to, data, size);
}

static void tell(uint32_t type, void *data, uint32_t size)
{
    uint32_t head[3] = {type, 1, size};
    if (move(put, head, sizeof(head)) || move(put, data, size))
        printf("window: cannot send %u\n", type);
}

int main(int argc, char **argv)
{
    uint32_t version = 1 << 16 | 8, screen[5], head[3], dump[4 + PAGES] = {0, WIDTH, HEIGHT, 24};
    char title[128] = "hello", stolen[] = "from the qube", rest[4096];
    int file = -1;

    if (argc != 2 || !strcmp(argv[1], "silent"))
        return 0;
    for (int i = 0; i < 100 && (file = open("/dev/dax0.0", O_RDWR | O_CLOEXEC)) < 0; i++)
        usleep(100000);
    uint32_t *memory = mmap(NULL, MAP_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, file, 0);
    if (memory == MAP_FAILED || !(host = libvchan_server_init(0, 6000, 4096, 4096))) {
        perror("window");
        return 1;
    }
    for (int i = 0; i < WIDTH * HEIGHT; i++)
        memory[i] = PICTURE;
    for (uint32_t i = 0; i < PAGES; i++)
        dump[4 + i] = i;
    while (libvchan_is_open(host) == VCHAN_WAITING)
        libvchan_wait(host);
    if (!strcmp(argv[1], "brief"))
        return 0;
    if (move(put, &version, sizeof(version)) || move(libvchan_read, screen, sizeof(screen)))
        return 1;
    /* The windows of two qubes must not cover each other. */
    tell(CREATE, (uint32_t[]){100 + 400 * (argv[1][0] == 'b'), 100, WIDTH, HEIGHT, 0, 0}, 24);
    tell(TITLE, title, sizeof(title));
    tell(DUMP, dump, sizeof(dump));
    tell(MAP, (uint32_t[]){0, 0}, 8);
    tell(SHMIMAGE, (uint32_t[]){0, 0, WIDTH, HEIGHT}, 16);
    tell(CLIPBOARD_DATA, stolen, sizeof(stolen)); /* nobody asked for it */
    while (!move(libvchan_read, head, sizeof(head)) && head[2] <= sizeof(rest) &&
           !move(libvchan_read, rest, head[2]))
        printf("guid sent %u\n", head[0]);
    return 0;
}
