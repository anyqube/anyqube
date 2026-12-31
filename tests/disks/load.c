/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Loads the drivers in /drivers, then starts template/init.c as the first program. That one
 * loads none: the kernel of the template has what it needs built in, that of Ubuntu does not. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <unistd.h>

int main(void)
{
    char name[256], path[300];
    FILE *list = fopen("/drivers/order", "re");

    if (getpid() != 1)
        return 1; /* must never run outside the VM */
    setvbuf(stdout, NULL, _IONBF, 0);
    while (list && fgets(name, sizeof(name), list)) {
        name[strcspn(name, "\n")] = 0;
        snprintf(path, sizeof(path), "/drivers/%s", name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0 || (syscall(SYS_finit_module, fd, "", 0) && errno != EEXIST)) {
            printf("cannot load the driver %s: %s\n", name, strerror(errno));
            reboot(RB_AUTOBOOT);
        }
        close(fd);
    }
    if (list) {
        fclose(list);
        execl("/init", "/init", (char *)NULL);
    }
    printf("cannot start /init: %s\n", strerror(errno));
    reboot(RB_AUTOBOOT); /* QEMU runs with -no-reboot, so this ends the VM */
}
