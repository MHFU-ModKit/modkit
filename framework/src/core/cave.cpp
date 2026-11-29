/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Code cave: a bump allocator over one RWX BSS block for wrappers and stubs; callers flush
 * the caches after writing (mhfu_hook_flush_caches). */
#include "internal.h"

#define CAVE_WORDS 1024   /* 4 KiB of instruction space */

__attribute__((aligned(64)))
static uint32_t g_cave[CAVE_WORDS];
static int      g_used = 0;

extern "C" uint32_t *mhfu_cave_alloc(int insn_count)
{
    if (insn_count <= 0) return 0;
    /* 4-word aligned chunks */
    int word_count = (insn_count + 3) & ~3;
    if (g_used + word_count > CAVE_WORDS) return 0;
    uint32_t *block = &g_cave[g_used];
    g_used += word_count;
    return block;
}
