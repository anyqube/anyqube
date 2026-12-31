/* SPDX-License-Identifier: GPL-2.0-or-later */
/* What the test VM runs after tests/vsock/init.c loaded the drivers: start QubesDB as a
 * qube does, read /name, write it back as /seen, power off or panic when the host sets /stop.
 * When the host sets /disk, it also mounts the private disk, counts in /clock, writes a file
 * for each new /write, and from then on obeys the power button. Otherwise it ignores that one. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include "qubesdb-client.h"

#define WORDS (20 * 1024 * 1024 / 8)
#define BUTTONS 8

static void say(qdb_handle_t db, char *path, char *text)
{
    if (!db || !qdb_write(db, path, text, strlen(text)))
        printf("cannot write %s to QubesDB\n", path);
}

/* Mounts the disk with the serial of the private disk. Returns 0, or the error. */
static int mount_private(void)
{
    char path[64], serial[32];

    mkdir("/sys", 0755);
    mkdir("/data", 0755);
    if (mount("sys", "/sys", "sysfs", 0, ""))
        return errno;
    for (char letter = 'a'; letter <= 'z'; letter++) {
        snprintf(path, sizeof(path), "/sys/block/vd%c/serial", letter);
        FILE *file = fopen(path, "re");
        if (!file)
            continue;
        if (!fgets(serial, sizeof(serial), file))
            serial[0] = 0;
        fclose(file);
        serial[strcspn(serial, "\n")] = 0;
        if (strcmp(serial, "anyqube-private"))
            continue;
        snprintf(path, sizeof(path), "/dev/vd%c", letter);
        return mount(path, "/data", "ext4", 0, "") ? errno : 0;
    }
    return ENODEV;
}

/* A child that counts ten times a second. The count stops while the VM is paused. */
static pid_t start_clock(void)
{
    pid_t pid = fork();
    char text[24];

    if (pid)
        return pid;
    qdb_handle_t db = qdb_open(NULL);
    for (unsigned int count = 1;; count++) {
        snprintf(text, sizeof(text), "%u", count);
        say(db, "/clock", text);
        usleep(100000);
    }
}

/* A child that makes 20 MiB which depend on the name, says so, waits 3 seconds, writes them to
 * the private disk and says how that ended. check_disks.py makes the same data to compare. */
static pid_t start_writer(const char *name)
{
    static uint64_t words[WORDS];
    pid_t pid = fork();
    char text[300];
    size_t done = 0;
    ssize_t n = 0;

    if (pid)
        return pid;
    qdb_handle_t db = qdb_open(NULL);
    for (size_t i = 0; i < WORDS; i++)
        words[i] = (i + (unsigned char)name[0]) * UINT64_C(0x9e3779b97f4a7c15);
    snprintf(text, sizeof(text), "/data/%s", name);
    int fd = open(text, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
    snprintf(text, sizeof(text), "%s starts", name);
    say(db, "/written", text);
    sleep(3);
    while (fd >= 0 && done < sizeof(words) &&
           (n = write(fd, (char *)words + done, sizeof(words) - done)) > 0)
        done += n;
    int good = fd >= 0 && n >= 0 && done == sizeof(words) && !fsync(fd) && !close(fd);
    snprintf(text, sizeof(text), "%s: %s", name, good ? "no error" : strerror(errno));
    say(db, "/written", text);
    _exit(0);
}

static int pressed(const int buttons[BUTTONS])
{
    struct input_event event;

    for (int i = 0; i < BUTTONS; i++)
        while (buttons[i] >= 0 && read(buttons[i], &event, sizeof(event)) == sizeof(event))
            if (event.type == EV_KEY && event.code == KEY_POWER && event.value == 1)
                return 1;
    return 0;
}

/* Works with the private disk until somebody presses the power button. */
static void use_disk(qdb_handle_t db)
{
    char last[200] = "", path[32];
    int buttons[BUTTONS], error = mount_private();
    pid_t clock, writer = 0;
    unsigned int len;

    for (int i = 0; i < BUTTONS; i++) {
        snprintf(path, sizeof(path), "/dev/input/event%d", i);
        buttons[i] = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    }
    say(db, "/mounted", error ? strerror(error) : "yes");
    if (error)
        return;
    clock = start_clock();
    while (!pressed(buttons)) {
        char *name = qdb_read(db, "/write", &len);
        if (name && len < sizeof(last) && strcmp(name, last)) {
            strcpy(last, name);
            if (writer)
                waitpid(writer, NULL, 0);
            writer = start_writer(name);
        }
        free(name);
        usleep(100000);
    }
    if (writer)
        waitpid(writer, NULL, 0);
    kill(clock, SIGKILL);
    waitpid(clock, NULL, 0);
    if (umount("/data"))
        printf("umount: %s\n", strerror(errno));
}

/* Returns true if the VM should panic. */
static int serve(void)
{
    char *daemon[] = {"/bin/qubesdb-daemon", "0", NULL}, *none[] = {NULL}, *name, *stop;
    qdb_handle_t db;
    unsigned int len;
    int status, ready = 0;
    pid_t pid;
    /* The daemon goes to the background once it has all settings. /name is read only
     * once: it must be there before the VM runs. */
    if (posix_spawn(&pid, daemon[0], NULL, NULL, daemon, none) ||
        waitpid(pid, &status, 0) != pid || status || !(db = qdb_open(NULL)) ||
        !(name = qdb_read(db, "/name", &len)) || !qdb_write(db, "/seen", name, len)) {
        printf("no /name from QubesDB\n");
        return 0;
    }
    char *window[] = {"/bin/window", name, NULL}; /* only in the test of the windows */
    if (!access(window[0], X_OK) && posix_spawn(&pid, window[0], NULL, NULL, window, none))
        printf("cannot start %s\n", window[0]);
    while (!(stop = qdb_read(db, "/stop", NULL))) {
        if (!ready && qdb_read(db, "/ready", NULL)) {
            printf("\nANYQUBE-INIT READY\n"); /* what template/files/etc/anyqube-private.sh says */
            ready = 1;
        }
        if (qdb_read(db, "/disk", NULL)) {
            use_disk(db);
            return 0;
        }
        usleep(100000);
    }
    return !strcmp(stop, "panic");
}

int main(void)
{
    if (getpid() != 1)
        return 1; /* must never run outside the VM */
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("the VM runs\n");
    for (int i = 0; i < 100 && access("/dev/vsock", R_OK); i++)
        usleep(100000);
    if (serve())
        return 0; /* the kernel panics when its first program ends */
    reboot(RB_POWER_OFF);
}
