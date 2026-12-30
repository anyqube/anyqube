/* SPDX-License-Identifier: GPL-2.0-or-later */
/* What the host and the VM write: each 8 byte word is its own number XOR a seed. So a word
 * that is wrong, old or in another place is noticed. measure.py makes the same pattern. */
#pragma once
#include <stddef.h>
#include <stdint.h>

static void fill(uint64_t *to, size_t bytes, uint64_t seed)
{
    for (size_t i = 0; i < bytes / sizeof(*to); i++)
        to[i] = i ^ seed;
}

/* Returns the offset of the first wrong word, or -1. */
static long first_wrong(const uint64_t *from, size_t bytes, uint64_t seed)
{
    for (size_t i = 0; i < bytes / sizeof(*from); i++)
        if (from[i] != (i ^ seed))
            return (long)(i * sizeof(*from));
    return -1;
}
