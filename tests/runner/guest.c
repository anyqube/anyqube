/* SPDX-License-Identifier: GPL-2.0-or-later */
/* What the test VM runs after tests/vsock/init.c loaded the drivers: start QubesDB as a
 * qube does, read /name, write it back as /seen, power off or panic when the host sets /stop. */
#define _GNU_SOURCE
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/wait.h>
#include <unistd.h>

#include "qubesdb-client.h"

/* Returns true if the VM should panic. */
static int serve(void)
{
    char *daemon[] = {"/bin/qubesdb-daemon", "0", NULL}, *none[] = {NULL}, *name, *stop;
    qdb_handle_t db;
    unsigned int len;
    int status;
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
    while (!(stop = qdb_read(db, "/stop", NULL)))
        usleep(100000);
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
