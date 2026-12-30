/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A wrong, old or misplaced word in the shared memory must be noticed. */
#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "pattern.h"

int main(void)
{
    uint64_t words[512];

    fill(words, sizeof(words), 42);
    assert(first_wrong(words, sizeof(words), 42) == -1);
    assert(first_wrong(words, sizeof(words), 43) == 0); /* from another round */
    ((unsigned char *)words)[4095] ^= 1;
    assert(first_wrong(words, sizeof(words), 42) == 4088);
    assert(first_wrong(words, 4088, 42) == -1);
    fill(words, sizeof(words), 42);
    memmove(words + 1, words, 8 * 100);
    assert(first_wrong(words, sizeof(words), 42) == 8);
    puts("unit_memory: PASS");
    return 0;
}
