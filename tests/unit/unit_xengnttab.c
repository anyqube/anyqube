// SPDX-License-Identifier: GPL-2.0-or-later
// Tests template/xengnttab.c with a normal file in place of /dev/dax0.0.
#define DEVICE "device"
#define DEVICE_SIZE "size"
#define IS_DEVICE S_ISREG
#include "../../template/xengnttab.c"
#include <sys/wait.h>

#define CHECK(ok) \
    do { \
        if (!(ok)) { \
            fprintf(stdout, "FAIL: %s:%d: %s\n", __FILE__, __LINE__, #ok); \
            exit(1); \
        } \
    } while (0)
enum { PAGES = 16 };

static void write_file(const char *name, const char *text, off_t size)
{
    int fd = open(name, O_RDWR | O_CREAT | O_TRUNC, 0600);

    CHECK(fd >= 0 && write(fd, text, strlen(text)) == (ssize_t)strlen(text));
    CHECK(!size || !ftruncate(fd, size));
    close(fd);
}

// What the library has written to stderr since the last call. main() sends that to a file.
static const char *said(void)
{
    static char text[1000];
    static off_t at;
    ssize_t n = pread(2, text, sizeof(text) - 1, at);

    CHECK(n >= 0);
    at += n;
    text[n] = 0;
    return text;
}

static void refused(int error, const char *text)
{
    CHECK(!xengntshr_open(NULL, 0) && errno == error);
    CHECK(strstr(said(), text));
}

int main(void)
{
    char folder[] = "/tmp/unit_xengnttab.XXXXXX";
    uint32_t refs[PAGES];
    uint8_t *all, *a, *b, *c;
    void *pages;
    int status;

    CHECK(mkdtemp(folder) && !chdir(folder));
    int log = open("log", O_RDWR | O_CREAT | O_APPEND, 0600);
    CHECK(log >= 0 && dup2(log, 2) == 2);

    refused(ENOENT, "no window memory: size: No such file");
    write_file("size", "nonsense", 0);
    refused(EINVAL, "no window memory: size:");
    write_file("size", "65536\n", 0);
    refused(ENOENT, "no window memory: device: No such file");
    CHECK(!mkfifo("device", 0600));
    refused(ENODEV, "no window memory: device is not a device");
    CHECK(!unlink("device"));
    write_file("device", "old", (PAGES - 1) * PAGE);
    refused(EFAULT, "no window memory: device is smaller than size says");
    write_file("device", "old", PAGES * PAGE);
    CHECK((pages = xengntshr_open(NULL, 0)));
    CHECK(xengntshr_open(NULL, 0) == pages); // the X server resets
    static uint8_t taken[PAGES + 1] = { [PAGES] = 1 }; // shows a read after the last page
    free(pool.taken);
    pool.taken = taken;

    if (!fork()) { // a second program: it does not have the pool of this one
        pool = (struct pool){ 0 };
        refused(EBUSY, "no window memory: device: Device or resource busy");
        exit(0);
    }
    CHECK(wait(&status) > 0 && !status);
    said();

    // Full, and the numbers and content of the pages.
    CHECK((all = xengntshr_share_pages(pages, 0, PAGES, refs, 0)));
    for (int i = 0; i < PAGES; i++)
        CHECK(refs[i] == (uint32_t)i);
    CHECK(!all[0] && !memcmp(all, all + 1, PAGES * PAGE - 1)); // "old" is gone
    memset(all, 7, PAGES * PAGE);
    CHECK(!*said());
    for (int i = 0; i < 3; i++)
        CHECK(!xengntshr_share_pages(pages, 0, 1, refs, 0) && errno == ENOSPC);
    const char *line = said();
    CHECK(strstr(line, "is full: 16 of 16") && strchr(line, '\n') == line + strlen(line) - 1);
    CHECK(!xengntshr_unshare(pages, all, PAGES));

    // Use after freeing, and other pages that are not taken.
    CHECK(xengntshr_unshare(pages, all, PAGES) == -1 && errno == EINVAL);
    CHECK((a = xengntshr_share_pages(pages, 0, 4, refs, 0)) == all && !a[0]);
    CHECK((b = xengntshr_share_pages(pages, 0, 4, refs, 0)) == all + 4 * PAGE && refs[3] == 7);
    CHECK((c = xengntshr_share_pages(pages, 0, 8, refs, 0)) == all + 8 * PAGE);
    CHECK(!xengntshr_unshare(pages, b, 4));
    CHECK(xengntshr_unshare(pages, b, 4) == -1);
    CHECK(xengntshr_unshare(pages, a, 5) == -1); // the last one is free
    CHECK(xengntshr_unshare(pages, a + 1, 1) == -1);
    CHECK(xengntshr_unshare(pages, a, 0) == -1);
    CHECK(xengntshr_unshare(pages, a - PAGE, 1) == -1);
    CHECK(xengntshr_unshare(pages, c, 9) == -1);
    CHECK(xengntshr_unshare(pages, c + 8 * PAGE, 1) == -1);

    // Free, but in too small pieces. Then the lowest place that is large enough.
    CHECK(!xengntshr_unshare(pages, c + 4 * PAGE, 4));
    CHECK(!xengntshr_share_pages(pages, 0, 5, refs, 0) && errno == ENOSPC);
    CHECK(strstr(said(), "8 of 16 pages are taken, and 5 in one piece"));
    CHECK(!xengntshr_unshare(pages, a, 1));
    CHECK(xengntshr_share_pages(pages, 0, 2, refs, 0) == b);
    CHECK(xengntshr_share_pages(pages, 0, 1, refs, 0) == a);
    CHECK(xengntshr_share_pages(pages, 0, 3, refs, 0) == c + 4 * PAGE);
    CHECK(!xengntshr_share_pages(pages, 0, 0, refs, 0) && errno == EINVAL);
    CHECK(!xengntshr_share_pages(pages, 0, -1, refs, 0) && errno == EINVAL);

    CHECK(!unlink("log") && !unlink("size") && !unlink("device") && !rmdir(folder));
    puts("unit_xengnttab: all passed");
    return 0;
}
