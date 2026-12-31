// SPDX-License-Identifier: GPL-2.0-or-later
// Takes the place of Xen's libxengnttab.so.1 in the VM, for the unchanged X driver of Qubes OS.
// The driver asks for shared memory for each picture. It gets a part of /dev/dax0.0, which the
// host shares, and as "references" the numbers of its pages, counted from the start of the device.
// Not safe for several threads; the X server makes and frees its pictures in one.
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef DEVICE // the unit test has files in their place
#define DEVICE "/dev/dax0.0"
#define DEVICE_SIZE "/sys/bus/dax/devices/dax0.0/size"
#define IS_DEVICE S_ISCHR
#endif
enum { PAGE = 4096 };

// All pages below low are taken. The lowest free place is used, so that the host needs few pages.
static struct pool {
    uint8_t *base, *taken;
    size_t pages, low, count;
    int full;
} pool;

static void *fail(const char *what, int error)
{
    fprintf(stderr, "anyqube: no window memory: %s: %s\n", what, strerror(error));
    errno = error;
    return NULL;
}

// The X server opens it again when it resets, and never closes it. So a process has one pool,
// which stays until its end.
void *xengntshr_open(void *logger, unsigned flags)
{
    unsigned long long size = 0;
    struct stat info;
    uint8_t *taken;
    void *base;
    FILE *file;
    int fd, error;

    (void)logger, (void)flags;
    if (pool.base)
        return &pool;
    if (!(file = fopen(DEVICE_SIZE, "re")))
        return fail(DEVICE_SIZE, errno);
    if (fscanf(file, "%llu", &size) != 1 || size < PAGE || size / PAGE > UINT32_MAX)
        size = 0;
    fclose(file);
    if (!size)
        return fail(DEVICE_SIZE, EINVAL);
    if ((fd = open(DEVICE, O_RDWR | O_CLOEXEC)) < 0)
        return fail(DEVICE, errno);
    if (fstat(fd, &info) || !IS_DEVICE(info.st_mode)) {
        close(fd);
        return fail(DEVICE " is not a device", ENODEV);
    }
    if (flock(fd, LOCK_EX | LOCK_NB)) { // held until this process ends
        error = errno == EWOULDBLOCK ? EBUSY : errno;
        close(fd);
        return fail(DEVICE, error);
    }
    taken = calloc(size / PAGE, 1);
    base = taken ? mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) : MAP_FAILED;
    if (base == MAP_FAILED) {
        error = errno;
        free(taken);
        close(fd);
        return fail(DEVICE, error);
    }
    // Tries the last page. Without this, using it could kill the X server with a bus error.
    if (madvise((uint8_t *)base + size - PAGE, PAGE, MADV_POPULATE_WRITE)) {
        error = errno;
        munmap(base, size);
        free(taken);
        close(fd);
        return fail(DEVICE " is smaller than " DEVICE_SIZE " says", error);
    }
    pool = (struct pool){ .base = base, .taken = taken, .pages = size / PAGE };
    return &pool;
}

int xengntshr_close(void *handle)
{
    (void)handle;
    return 0;
}

// Returns the first of count free pages in one piece, or the number of all pages.
static size_t find(size_t count)
{
    size_t run = 0;

    while (pool.low < pool.pages && pool.taken[pool.low])
        pool.low++;
    for (size_t at = pool.low; at < pool.pages; at++) {
        run = pool.taken[at] ? 0 : run + 1;
        if (run == count)
            return at + 1 - count;
    }
    return pool.pages;
}

void *xengntshr_share_pages(void *handle, uint32_t domain, int count, uint32_t *refs, int writable)
{
    size_t first;

    (void)domain, (void)writable;
    if (!handle || count <= 0) {
        errno = EINVAL;
        return NULL;
    }
    first = find(count);
    if (first == pool.pages) {
        if (!pool.full)
            fprintf(stderr, "anyqube: the window memory is full: %zu of %zu pages are taken, "
                    "and %d in one piece are wanted\n", pool.count, pool.pages, count);
        pool.full = 1;
        errno = ENOSPC;
        return NULL;
    }
    memset(pool.taken + first, 1, count);
    pool.count += count;
    for (int i = 0; i < count; i++)
        refs[i] = first + i;
    return memset(pool.base + first * PAGE, 0, (size_t)count * PAGE);
}

int xengntshr_unshare(void *handle, void *start, uint32_t count)
{
    uintptr_t offset = (uintptr_t)start - (uintptr_t)pool.base; // too large if it is before base
    size_t first = offset / PAGE;

    if (!handle || !count || offset % PAGE || first >= pool.pages || count > pool.pages - first ||
        memchr(pool.taken + first, 0, count)) {
        errno = EINVAL; // not taken, or freed before
        return -1;
    }
    memset(pool.taken + first, 0, count);
    pool.count -= count;
    if (first < pool.low)
        pool.low = first;
    if (pool.count < pool.pages / 4 * 3) // not at once, or a busy program could fill the log
        pool.full = 0;
    return 0;
}

// QEMU and programs that use Xen's libxenctrl do not start without these. None of them can work here.
#define MISSING(type, name, result) \
    type name(void); \
    type name(void) { errno = ENOSYS; return result; }
MISSING(void *, xengntshr_share_page_notify, NULL)
MISSING(void *, xengnttab_open, NULL)
MISSING(int, xengnttab_close, -1)
MISSING(int, xengnttab_set_max_grants, -1)
MISSING(void *, xengnttab_map_grant_ref, NULL)
MISSING(void *, xengnttab_map_grant_refs, NULL)
MISSING(void *, xengnttab_map_domain_grant_refs, NULL)
MISSING(void *, xengnttab_map_grant_ref_notify, NULL)
MISSING(int, xengnttab_unmap, -1)
MISSING(int, xengnttab_grant_copy, -1)
