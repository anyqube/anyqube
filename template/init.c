// SPDX-License-Identifier: GPL-2.0-or-later
// First program in the VM. Puts a temporary writable layer over the read-only
// template, copies our files into that layer, and starts the template's systemd.
// Before that it checks the disks, and turns the VM off if one is missing or unknown: the
// Qubes scripts would format an empty private disk and repair a damaged one.
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/dm-ioctl.h>
#include <linux/fs.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static void stop(void)
{
    sync();
    reboot(RB_AUTOBOOT); // QEMU runs with -no-reboot, so this ends the VM
    _exit(1);
}

static void die(const char *what)
{
    fprintf(stderr, "ANYQUBE-INIT FAIL %s: %s\n", what, strerror(errno));
    stop();
}

__attribute__((format(printf, 1, 2))) static void refuse(const char *format, ...)
{
    va_list args;

    fputs("ANYQUBE-INIT FAIL ", stderr);
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
    fputs(". No disk was changed.\n", stderr);
    stop();
}

enum { ROOT, LAYER, SWAP, PRIVATE, MODULES, DISKS };
static const char *const serials[DISKS] = {
    "anyqube-root", "anyqube-layer", "anyqube-swap", "anyqube-private", "anyqube-modules"
};

// Finds the disks by their serials, because the order of the names is not fixed.
// Every disk must be known, and each serial must be there exactly once.
static void find_disks(char out[DISKS][40])
{
    DIR *d = opendir("/sys/block");
    struct dirent *e;

    if (!d)
        die("/sys/block");
    while ((e = readdir(d))) {
        char path[300], got[32] = "";
        int i = 0;

        // Only real disks have this; loop and device-mapper devices do not.
        snprintf(path, sizeof(path), "/sys/block/%s/device", e->d_name);
        if (e->d_name[0] == '.' || access(path, F_OK))
            continue;
        snprintf(path, sizeof(path), "/sys/block/%s/serial", e->d_name);
        FILE *f = fopen(path, "r");
        if (f) {
            if (fgets(got, sizeof(got), f))
                got[strcspn(got, "\n")] = 0;
            fclose(f);
        }
        while (i < DISKS && strcmp(got, serials[i]))
            i++;
        if (i == DISKS)
            refuse("disk %s has the unknown serial '%s'", e->d_name, got);
        if (out[i][0])
            refuse("two disks have the serial '%s'", got);
        snprintf(out[i], sizeof(out[i]), "/dev/%.32s", e->d_name);
    }
    closedir(d);
    for (int i = 0; i < DISKS; i++)
        if (!out[i][0])
            refuse("no disk has the serial '%s'", serials[i]);
}

static uint32_t le32(const unsigned char *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static void check_private(const char *disk)
{
    unsigned char super[1024]; // the ext4 superblock, which starts at byte 1024
    int fd = open(disk, O_RDONLY | O_CLOEXEC);
    uint64_t size, blocks;
    uint32_t crc = ~0U;

    if (fd < 0 || ioctl(fd, BLKGETSIZE64, &size))
        die(disk);
    if (pread(fd, super, sizeof(super), 1024) != sizeof(super) ||
        super[0x38] != 0x53 || super[0x39] != 0xef)
        refuse("the private disk is empty or has no ext4 file system");
    // new-private.sh sets this label. It shows that the disk was meant to be used here.
    if (memcmp(super + 0x78, serials[PRIVATE], strlen(serials[PRIVATE]) + 1))
        refuse("the private disk does not have the label '%s'", serials[PRIVATE]);
    for (int i = 0; i < 1020; i++) { // CRC-32C, in the last four bytes
        crc ^= super[i];
        for (int bit = 0; bit < 8; bit++)
            crc = crc >> 1 ^ (crc & 1 ? 0x82f63b78 : 0);
    }
    if (le32(super + 0x64) & 0x400 && crc != le32(super + 1020)) // only with metadata_csum
        refuse("the private disk is damaged: wrong checksum of the ext4 superblock");
    blocks = le32(super + 0x4);
    if (le32(super + 0x60) & 0x80) // the 64bit feature
        blocks |= (uint64_t)le32(super + 0x150) << 32;
    if (le32(super + 0x18) > 6 || blocks > size >> (10 + le32(super + 0x18)))
        refuse("the private disk is smaller than its file system");
    close(fd);
}

// The host makes the layer and the swap disk new at each start, so they hold no data. If one
// does, it is another disk with a wrong serial, which the VM would overwrite. Reads all of it.
static void check_new(const char *disk, const char *name, int is_swap)
{
    static _Alignas(4096) unsigned char buf[1 << 20];
    int fd = open(disk, O_RDONLY | O_DIRECT | O_CLOEXEC);
    uint64_t size, done = 0;

    if (fd < 0 || ioctl(fd, BLKGETSIZE64, &size))
        die(disk);
    while (done < size) {
        ssize_t n = read(fd, buf, sizeof(buf));
        if (n <= 0)
            die(disk);
        if (is_swap && !done) {
            // Leaves out the parts of the header that mkswap fills: version, size and UUID,
            // and the signature. All of the rest must be zero.
            if (n < 4096 || memcmp(buf + 4086, "SWAPSPACE2", 10))
                refuse("the %s disk has no swap header", name);
            memset(buf + 1024, 0, 8);
            memset(buf + 1036, 0, 16);
            memset(buf + 4086, 0, 10);
        }
        if (buf[0] || memcmp(buf, buf + 1, n - 1))
            refuse("the %s disk already contains data", name);
        done += n;
    }
    close(fd);
}

// Mounts the disk with the kernel modules, which must be those of the running kernel.
// etc gets the directory on it that belongs in /etc.
static void mount_modules(const char *disk, char *etc, size_t size)
{
    struct utsname kernel;
    char path[128];

    if (uname(&kernel) || mkdir("/modules", 0755))
        die("/modules");
    if (mount(disk, "/modules", "ext4", MS_RDONLY | MS_NOSUID | MS_NODEV, ""))
        refuse("the modules disk has no usable ext4 file system");
    snprintf(path, sizeof(path), "/modules/%s/modules.dep", kernel.release);
    if (access(path, F_OK))
        refuse("the modules disk has no modules for the kernel %s", kernel.release);
    snprintf(etc, size, "/modules/%s/etc", kernel.release);
}

static void make_snapshot(const char *origin, const char *layer)
{
    static union {
        struct dm_ioctl io;
        char space[4096];
    } u;
    struct dm_target_spec *spec = (void *)(u.space + sizeof(u.io));
    uint64_t bytes;
    int fd = open(origin, O_RDONLY | O_CLOEXEC);
    int ctl = open("/dev/mapper/control", O_RDWR | O_CLOEXEC);
    const unsigned long steps[] = { DM_DEV_CREATE, DM_TABLE_LOAD, DM_DEV_SUSPEND };

    if (fd < 0 || ctl < 0 || ioctl(fd, BLKGETSIZE64, &bytes))
        die(origin);
    close(fd);
    for (int i = 0; i < 3; i++) {
        memset(&u, 0, sizeof(u));
        u.io.version[0] = DM_VERSION_MAJOR;
        u.io.data_size = sizeof(u);
        u.io.data_start = sizeof(u.io);
        strcpy(u.io.name, "dmroot");
        if (steps[i] == DM_TABLE_LOAD) {
            u.io.target_count = 1;
            spec->length = bytes / 512;
            strcpy(spec->target_type, "snapshot");
            // N: the layer is not meant to survive a restart.
            snprintf((char *)(spec + 1), 256, "%s %s N 16", origin, layer);
        }
        if (ioctl(ctl, steps[i], &u)) // the last step, without a flag, starts it
            die("device-mapper");
    }
    close(ctl);
}

static void copy_files(const char *from, const char *to)
{
    DIR *d = opendir(from);
    struct dirent *e;

    if (!d)
        die(from);
    while ((e = readdir(d))) {
        char src[512], dst[512], buf[4096];
        struct stat st;
        ssize_t n;

        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, ".."))
            continue;
        if (snprintf(src, sizeof(src), "%s/%s", from, e->d_name) >= (int)sizeof(src) ||
            snprintf(dst, sizeof(dst), "%s/%s", to, e->d_name) >= (int)sizeof(dst))
            die("path too long");
        if (stat(src, &st))
            die(src);
        if (S_ISDIR(st.st_mode)) {
            if (mkdir(dst, 0755) && errno != EEXIST)
                die(dst);
            copy_files(src, dst);
            continue;
        }
        int in = open(src, O_RDONLY);
        int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC, st.st_mode & 0777);
        if (in < 0 || out < 0)
            die(dst);
        while ((n = read(in, buf, sizeof(buf))) > 0)
            if (write(out, buf, n) != n)
                die(dst);
        if (n < 0 || close(out))
            die(dst);
        close(in);
    }
    closedir(d);
}

// Reads what fsck.ext4 -C writes: "STEP DONE ALL NAME" in each line, many per second. Shows the last
// of them every 10 seconds. Returns 0 at the end.
static int show_progress(int fd, int read_now)
{
    static char line[64], got[4096];
    static size_t length;
    static unsigned int step;
    static unsigned long done, all;
    static time_t next;
    struct timespec now;
    ssize_t n = read_now ? read(fd, got, sizeof(got)) : 1;

    for (ssize_t i = 0; read_now && i < n; i++) {
        if (got[i] != '\n') {
            if (length < sizeof(line) - 1) // the name at the end may be cut
                line[length++] = got[i];
            continue;
        }
        line[length] = 0;
        length = 0;
        if (sscanf(line, "%u %lu %lu", &step, &done, &all) != 3 || !all)
            step = 0;
    }
    clock_gettime(CLOCK_MONOTONIC, &now);
    if (!next)
        next = now.tv_sec + 10;
    if (step && now.tv_sec >= next) {
        next = now.tv_sec + 10;
        fprintf(stderr, "ANYQUBE-INIT PROGRESS checking the private disk: step %u of 5, %.0f %%\n",
                step, 100.0 * done / all);
    }
    return n > 0;
}

// Checks and repairs the private disk with the template's own program, before the Qubes
// scripts do so without telling the host. boot.sh shows the NOTE lines there.
static void repair_private(const char *disk)
{
    static char out[65536], rest[4096], number[16];
    size_t used = 0;
    ssize_t n = 1;
    int fds[2], more[2], status;
    pid_t pid;

    if (mount("proc", "/proc", "proc", 0, "") || pipe(fds) || pipe(more) || (pid = fork()) < 0)
        die("start fsck.ext4");
    if (!pid) {
        dup2(fds[1], 1);
        dup2(fds[1], 2);
        close(fds[0]);
        close(fds[1]);
        close(more[0]);
        snprintf(number, sizeof(number), "%d", more[1]);
        // -f: also when the disk is marked clean. -p: only repairs that need no decision.
        // -C: writes its progress to this pipe.
        execl("/usr/sbin/fsck.ext4", "fsck.ext4", "-f", "-p", "-C", number, disk, (char *)NULL);
        _exit(127);
    }
    close(fds[1]);
    close(more[1]);
    struct pollfd from[] = { { .fd = fds[0], .events = POLLIN }, { .fd = more[0], .events = POLLIN } };
    while (n > 0) { // until fsck.ext4 has closed its output
        if (poll(from, 2, 1000) < 0)
            die("poll");
        if (!show_progress(more[0], from[1].revents))
            from[1].fd = -1; // poll leaves it out
        if (!from[0].revents)
            continue;
        n = used < sizeof(out) - 1 ? read(fds[0], out + used, sizeof(out) - 1 - used)
                                   : read(fds[0], rest, sizeof(rest));
        if (n > 0 && used < sizeof(out) - 1)
            used += n;
    }
    close(fds[0]);
    close(more[0]);
    if (waitpid(pid, &status, 0) != pid || umount("/proc"))
        die("fsck.ext4");
    if (WIFEXITED(status) && !WEXITSTATUS(status))
        return;
    // The text can contain file names from the disk; boot.sh removes control characters.
    for (char *line = strtok(out, "\r\n"); line; line = strtok(NULL, "\r\n"))
        fprintf(stderr, "ANYQUBE-INIT NOTE fsck.ext4: %s\n", line);
    if (used == sizeof(out) - 1)
        fputs("ANYQUBE-INIT NOTE fsck.ext4: (more lines were cut)\n", stderr);
    if (!WIFEXITED(status) || WEXITSTATUS(status) & ~3) { // 1 and 2: all errors are repaired
        fputs("ANYQUBE-INIT FAIL the private disk could not be checked and repaired. "
              "Parts of it may have been changed.\n", stderr);
        stop();
    }
    fputs("ANYQUBE-INIT NOTE The private disk has been repaired. "
          "Files are missing if fsck.ext4 removed something.\n", stderr);
}

int main(void)
{
    char disks[DISKS][40] = { "" }, origin[48], etc[128];

    umask(022);
    if (mount("dev", "/dev", "devtmpfs", 0, "") || mount("sys", "/sys", "sysfs", 0, ""))
        die("mount /dev and /sys");
    int fd = open("/dev/console", O_RDWR);
    for (int i = 0; fd >= 0 && i < 3; i++)
        dup2(fd, i);

    find_disks(disks);
    check_private(disks[PRIVATE]);
    mount_modules(disks[MODULES], etc, sizeof(etc));
    check_new(disks[SWAP], "swap", 1);
    check_new(disks[LAYER], "layer", 0);
    snprintf(origin, sizeof(origin), "%s3", disks[ROOT]); // partition 3 is the root
    make_snapshot(origin, disks[LAYER]);
    // The template's fstab uses this name.
    if (symlink("../dm-0", "/dev/mapper/dmroot") && errno != EEXIST)
        die("/dev/mapper/dmroot");
    if (mount("/dev/dm-0", "/root", "ext4", MS_NOATIME, ""))
        die("mount the template");
    copy_files(etc, "/root/etc"); // keeps rare network protocols from loading by themselves
    copy_files("/files", "/root");
    if (mount("/modules", "/root/usr/lib/modules", NULL, MS_MOVE, NULL))
        die("mount the modules");

    if (mount("/dev", "/root/dev", NULL, MS_MOVE, NULL) || umount("/sys") ||
        chdir("/root") || mount(".", "/", NULL, MS_MOVE, NULL) || chroot(".") || chdir("/"))
        die("switch to the template");
    repair_private(disks[PRIVATE]);
    execl("/sbin/init", "/sbin/init", (char *)NULL);
    die("/sbin/init");
}
