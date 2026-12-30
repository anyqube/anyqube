/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The only program in the test VM: load drivers, greet the host, move 100 MiB
 * each way over a vchan, power off. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/vm_sockets.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>

#include "bulk.h"
#include "hello.h"

#define VCHAN_PORT_NOBODY 114

static void load_modules(void)
{
    char name[256], path[300];
    FILE *list = fopen("/modules/order", "r");

    if (!list)
        return;
    while (fgets(name, sizeof(name), list)) {
        name[strcspn(name, "\n")] = 0;
        snprintf(path, sizeof(path), "/modules/%s", name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0 || (syscall(SYS_finit_module, fd, "", 0) && errno != EEXIST))
            printf("module %s: %s\n", name, strerror(errno));
        if (fd >= 0)
            close(fd);
    }
    fclose(list);
}

static int greet_host(void)
{
    unsigned int cid = 0;
    int dev = -1;

    for (int i = 0; i < 100; i++) { /* the device appears a moment after boot */
        dev = open("/dev/vsock", O_RDONLY | O_CLOEXEC);
        if (dev >= 0 && !ioctl(dev, IOCTL_VM_SOCKETS_GET_LOCAL_CID, &cid) &&
            cid >= 3 && cid <= 0xffff)
            break;
        if (dev >= 0)
            close(dev);
        dev = -1;
        usleep(100000);
    }
    if (dev < 0) {
        printf("no usable vsock device, cid=%u\n", cid);
        return -1;
    }
    close(dev);

    struct sockaddr_vm host = {
        .svm_family = AF_VSOCK,
        .svm_cid = VMADDR_CID_HOST,
        .svm_port = host_port(cid, VCHAN_PORT_QUBESDB),
    };
    int fd = socket(AF_VSOCK, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0 || connect(fd, (struct sockaddr *)&host, sizeof(host))) {
        printf("connect: %s\n", strerror(errno));
        return -1;
    }
    int ret = say_hello(fd, cid);
    close(fd);
    return ret;
}

/* Nothing on the host listens on this port. */
static int gives_up_on_host(void)
{
    struct timespec from, to;

    clock_gettime(CLOCK_MONOTONIC, &from);
    libvchan_t *c = libvchan_client_init(0, VCHAN_PORT_NOBODY);
    int error = errno;
    clock_gettime(CLOCK_MONOTONIC, &to);
    long took = (long)(to.tv_sec - from.tv_sec);
    printf("connect to nobody: %s after %ld s\n", c ? "connected" : strerror(error), took);
    return c || error != ETIMEDOUT || took < 9 || took > 13;
}

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (getpid() != 1) {
        fprintf(stderr, "this program must be the VM's init\n");
        return 1;
    }
    mkdir("/dev", 0755);
    if (mount("devtmpfs", "/dev", "devtmpfs", 0, NULL))
        printf("devtmpfs: %s\n", strerror(errno));
    load_modules();
    execl("/runner_test", "runner_test", NULL); /* only in the VM of tests/runner */
    int bad = greet_host();
    if (!bad)
        bad = bulk_test() || bulk_test_listen() || gives_up_on_host();
    printf("ANYQUBE-GUEST %s\n", bad ? "FAIL" : "PASS");
    sync();
    reboot(RB_AUTOBOOT); /* QEMU runs with -no-reboot, so this ends the VM */
    for (;;)
        pause();
}
