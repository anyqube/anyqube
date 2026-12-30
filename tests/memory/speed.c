/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Runs in a tiny VM, started by tests/vsock/init.c. Copies 64 MB from the memory shared with
 * the host and 64 MB to it, five times for each way to map it. measure.py is the other side: it
 * writes the first half of the memory and checks the second half. */
#define _GNU_SOURCE
#include <cpuid.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <immintrin.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "pattern.h"

#define MB ((size_t)1 << 20)
#define HALF (64 * MB)
#define ROUNDS 5
#define LIMIT_NS 10000000000LL /* a copy stops after 10 s, so that slow memory gets a number too */

struct took {
    size_t bytes;
    long long ns;
};

static char device[300]; /* the directory of the shared memory device in /sys */
static unsigned long long address;
static uint64_t *own; /* normal memory of the VM */

static void end(void)
{
    printf("MEM-END\n");
    tcdrain(STDOUT_FILENO);
    reboot(RB_AUTOBOOT); /* QEMU runs with -no-reboot, so this ends the VM */
    for (;;)
        pause();
}

static void fail(const char *what)
{
    printf("MEM-FAIL %s: %s\n", what, strerror(errno));
    end();
}

static int on_kvm(void)
{
    unsigned int eax, name[4] = {0};

    __cpuid(1, eax, name[0], name[1], name[2]);
    if (!(name[1] & (1u << 31))) /* no hypervisor at all */
        return 0;
    __cpuid(0x40000000, eax, name[0], name[1], name[2]);
    name[3] = 0;
    return !strcmp((char *)name, "KVMKVMKVM");
}

static int read_text(const char *name, char *text, size_t size)
{
    char path[400];
    snprintf(path, sizeof(path), "%s/%s", device, name);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    ssize_t got = fd < 0 ? -1 : read(fd, text, size - 1);
    if (fd >= 0)
        close(fd);
    text[got > 0 ? got : 0] = 0;
    return got > 0;
}

static void find_device(void)
{
    char text[1000], path[400];
    unsigned long long last;
    struct dirent *entry;
    DIR *all = opendir("/sys/bus/pci/devices");

    if (!all)
        fail("/sys/bus/pci/devices");
    while ((entry = readdir(all))) {
        snprintf(device, sizeof(device), "/sys/bus/pci/devices/%s", entry->d_name);
        if (read_text("vendor", text, sizeof(text)) && !strcmp(text, "0x1af4\n") &&
            read_text("device", text, sizeof(text)) && !strcmp(text, "0x1110\n"))
            break;
    }
    closedir(all);
    errno = ENODEV;
    if (!entry || !read_text("resource", text, sizeof(text)) ||
        sscanf(text, "%*[^\n]\n%*[^\n]\n%llx %llx", &address, &last) != 2 ||
        last - address + 1 != 2 * HALF)
        fail("shared memory device");
    snprintf(path, sizeof(path), "%s/enable", device);
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0 || write(fd, "1", 1) != 1)
        fail("enable");
    close(fd);
}

/* How Linux really mapped the device. It may choose another type than the one asked for. */
static void real_type(char type[32])
{
    unsigned long long from;
    char line[200], found[32];
    FILE *list = fopen("/sys/kernel/debug/x86/pat_memtype_list", "re");

    strcpy(type, "unknown");
    while (list && fgets(line, sizeof(line), list))
        if (sscanf(line, "PAT: [mem %llx-%*x] %31s", &from, found) == 2 && from == address)
            strcpy(type, found);
    if (list)
        fclose(list);
}

/* Memory accesses must not move out of the measured time. */
static struct took copy(void *to, const void *from)
{
    struct timespec start, now;
    struct took took = {0, 0};

    _mm_mfence();
    clock_gettime(CLOCK_MONOTONIC, &start);
    do {
        memcpy((char *)to + took.bytes, (const char *)from + took.bytes, MB);
        took.bytes += MB;
        _mm_sfence(); /* write-combining memory gets the data only now */
        clock_gettime(CLOCK_MONOTONIC, &now);
        took.ns = (now.tv_sec - start.tv_sec) * 1000000000LL + now.tv_nsec - start.tv_nsec;
    } while (took.bytes < HALF && took.ns < LIMIT_NS);
    return took;
}

static void measure(const char *way, uint64_t *shared, int is_shared)
{
    uint64_t *second = shared + HALF / sizeof(*shared);
    char line[40];

    /* The first use of a page by the VM is slow for another reason, so it is not measured. */
    for (size_t at = 0; at < 2 * HALF; at += 4096)
        ((volatile char *)shared)[at] = 0;
    printf("MEM-WAY %s yes\n", way);
    for (int i = 0; i < ROUNDS; i++) {
        printf("MEM-READY %s\n", way);
        if (!fgets(line, sizeof(line), stdin))
            fail("no seed from the host");
        uint64_t seed = strtoull(line, NULL, 16);
        if (!is_shared)
            fill(shared, HALF, seed);
        memset(own, 0, HALF);
        struct took in = copy(own, shared);
        long wrong = first_wrong(own, in.bytes, seed);
        if (wrong >= 0) {
            printf("MEM-WRONG %s %ld\n", way, wrong);
            end();
        }
        fill(own, HALF, ~seed);
        struct took out = copy(second, own);
        if (!is_shared && (wrong = first_wrong(second, out.bytes, ~seed)) >= 0) {
            printf("MEM-WRONG %s %ld\n", way, wrong);
            end();
        }
        printf("MEM-DONE %s %zu %lld %zu %lld\n", way, in.bytes, in.ns, out.bytes, out.ns);
        if (!fgets(line, sizeof(line), stdin)) /* the memory must stay as it is until then */
            fail("the host did not check");
    }
}

/* Two mappings of different types must not exist at once, so each is removed at its end. */
static void try_way(const char *way, const char *path, off_t offset, const char *want)
{
    char type[32];
    int fd = open(path, O_RDWR | O_CLOEXEC); /* without O_SYNC, which would mean uncached */
    void *shared = fd < 0 ? MAP_FAILED
                          : mmap(NULL, 2 * HALF, PROT_READ | PROT_WRITE, MAP_SHARED, fd, offset);

    if (shared == MAP_FAILED) {
        printf("MEM-WAY %s no %s\n", way, strerror(errno));
    } else {
        real_type(type);
        if (!strncmp(type, want, strlen(want)))
            measure(way, shared, 1);
        else
            printf("MEM-WAY %s no Linux made it %s\n", way, type);
        munmap(shared, 2 * HALF);
    }
    if (fd >= 0)
        close(fd);
}

/* The memory module. Linux makes the file a moment after boot, or never. */
static void try_dax(void)
{
    const char *path = "/dev/dax0.0";
    char text[40] = "";
    struct stat file;
    int fd = -1;

    for (int i = 0; i < 100 && (fd = open(path, O_RDWR | O_CLOEXEC)) < 0; i++)
        usleep(100000);
    if (fd < 0) {
        printf("MEM-WAY dax no %s did not appear%s\n", path, access("/dev/pmem0", F_OK) ? "" :
               ", but /dev/pmem0 did: Linux did not accept the header");
        return;
    }
    strcpy(device, "/sys/bus/dax/devices/dax0.0");
    if (fstat(fd, &file) || !S_ISCHR(file.st_mode) || !read_text("size", text, sizeof(text)) ||
        strtoull(text, NULL, 10) != 2 * HALF) {
        printf("MEM-WAY dax no %s is not the memory module\n", path);
    } else {
        void *shared = mmap(NULL, 2 * HALF, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (shared == MAP_FAILED) {
            printf("MEM-WAY dax no %s: %s\n", path, strerror(errno));
        } else {
            measure("dax", shared, 1);
            munmap(shared, 2 * HALF);
        }
    }
    close(fd);
}

/* The firmware marks the area of all devices as uncached in the processor's MTRR registers.
 * Then Linux refuses a cached mapping. This removes the mark, for this short-lived VM only. */
static void allow_cached(void)
{
    unsigned long long base, size;
    unsigned int number;
    char line[200];

    if (mount("proc", "/proc", "proc", 0, NULL) && errno != EBUSY)
        return;
    FILE *list = fopen("/proc/mtrr", "re");
    while (list && fgets(line, sizeof(line), list)) {
        if (sscanf(line, "reg%u: base=%llx (%*[^)]), size=%lluMB", &number, &base, &size) != 3 ||
            !strstr(line, "uncachable") || address < base || address >= base + size * MB)
            continue;
        int fd = open("/proc/mtrr", O_WRONLY | O_CLOEXEC);
        if (fd < 0 || dprintf(fd, "disable=%u\n", number) < 0)
            printf("mtrr: %s\n", strerror(errno));
        if (fd >= 0)
            close(fd);
    }
    if (list)
        fclose(list);
}

static void *normal_memory(size_t bytes)
{
    void *memory = mmap(NULL, bytes, PROT_READ | PROT_WRITE,
                        MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE, -1, 0);
    if (memory == MAP_FAILED)
        fail("normal memory");
    memset(memory, 1, bytes);
    return memory;
}

int main(void)
{
    struct termios tty;
    struct utsname kernel;
    char path[400];

    setvbuf(stdout, NULL, _IOLBF, 0);
    if (getpid() != 1) {
        fprintf(stderr, "this program must be the VM's init\n");
        return 1;
    }
    if (!tcgetattr(STDIN_FILENO, &tty)) {
        tty.c_lflag &= ~(tcflag_t)ECHO;
        tcsetattr(STDIN_FILENO, TCSANOW, &tty);
    }
    if (!on_kvm()) {
        printf("MEM-NOKVM\n");
        end();
    }
    mkdir("/sys", 0755);
    mkdir("/proc", 0755);
    if (mount("sysfs", "/sys", "sysfs", 0, NULL))
        fail("sysfs");
    if (mount("debugfs", "/sys/kernel/debug", "debugfs", 0, NULL))
        printf("debugfs: %s\n", strerror(errno)); /* then every type is "unknown" */
    if (!uname(&kernel))
        printf("MEM-KERNEL %s\n", kernel.release);
    own = normal_memory(HALF);
    try_dax();
    find_device();

    snprintf(path, sizeof(path), "%s/resource2_wc", device);
    try_way("resource2_wc", path, 0, "write-combining");
    snprintf(path, sizeof(path), "%s/resource2", device);
    try_way("resource2", path, 0, "uncached");
    allow_cached(); /* last, so that the other ways are measured as in a normal VM */
    try_way("devmem", "/dev/mem", (off_t)address, "write-back");
    measure("normal", normal_memory(2 * HALF), 0);
    end();
}
