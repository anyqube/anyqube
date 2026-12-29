// SPDX-License-Identifier: GPL-2.0-or-later
// First program in the VM. Puts a temporary writable layer over the read-only
// template, copies our files into that layer, and starts the template's systemd.
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/dm-ioctl.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

static void die(const char *what)
{
    fprintf(stderr, "ANYQUBE-INIT FAIL %s: %s\n", what, strerror(errno));
    sync();
    reboot(RB_AUTOBOOT); // QEMU runs with -no-reboot, so this ends the VM
    _exit(1);
}

// Finds a disk by its serial, because the order of the names is not fixed.
static void find_disk(const char *serial, const char *suffix, char *out, size_t size)
{
    DIR *d = opendir("/sys/block");
    struct dirent *e;

    if (!d)
        die("/sys/block");
    while ((e = readdir(d))) {
        char path[300], got[32] = "";
        snprintf(path, sizeof(path), "/sys/block/%s/serial", e->d_name);
        FILE *f = fopen(path, "r");
        if (!f)
            continue;
        if (fgets(got, sizeof(got), f))
            got[strcspn(got, "\n")] = 0;
        fclose(f);
        if (!strcmp(got, serial)) {
            snprintf(out, size, "/dev/%.32s%s", e->d_name, suffix);
            closedir(d);
            return;
        }
    }
    errno = ENODEV;
    die(serial);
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

int main(void)
{
    char origin[64], layer[64];

    umask(022);
    if (mount("dev", "/dev", "devtmpfs", 0, "") || mount("sys", "/sys", "sysfs", 0, ""))
        die("mount /dev and /sys");
    int fd = open("/dev/console", O_RDWR);
    for (int i = 0; fd >= 0 && i < 3; i++)
        dup2(fd, i);

    find_disk("anyqube-root", "3", origin, sizeof(origin)); // partition 3 is the root
    find_disk("anyqube-layer", "", layer, sizeof(layer));
    make_snapshot(origin, layer);
    // The template's fstab uses this name.
    if (symlink("../dm-0", "/dev/mapper/dmroot") && errno != EEXIST)
        die("/dev/mapper/dmroot");
    if (mount("/dev/dm-0", "/root", "ext4", MS_NOATIME, ""))
        die("mount the template");
    copy_files("/files", "/root");

    if (mount("/dev", "/root/dev", NULL, MS_MOVE, NULL) || umount("/sys") ||
        chdir("/root") || mount(".", "/", NULL, MS_MOVE, NULL) || chroot(".") || chdir("/"))
        die("switch to the template");
    execl("/sbin/init", "/sbin/init", (char *)NULL);
    die("/sbin/init");
}
