/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Host stand-ins for hooks.cpp's PSP side: game memory is a word array, the log a counter per
 * line, and the code cave a word array whose words are emitted for HOST_CAVE (wrap.cpp's
 * emitters), so a test can run them there. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "internal.h"
#include "wrap.h"

#define MEM_WORDS  0x1000
#define CAVE_WORDS 0x1000
#define HOST_CAVE  0x08F00000u   /* in user RAM, the region the PRX's cave is in; noaddr */

static uint32_t g_mem[MEM_WORDS];
static char     g_log[64][160];
static int      g_log_count;
static uint32_t g_cave[CAVE_WORDS];
static int      g_cave_used;        /* 0: not even the common routines yet */
static uint32_t g_last_wrapper;

extern "C" volatile uint32_t *mhfu_host_word(uint32_t addr)
{
    return &g_mem[(addr >> 2) % MEM_WORDS];
}

extern "C" void mhfu_log(const char *fmt, ...)
{
    va_list arguments;
    va_start(arguments, fmt);
    vsnprintf(g_log[g_log_count % 64], sizeof(g_log[0]), fmt, arguments);
    va_end(arguments);
    g_log_count++;
}

/* the save and restore routines, at the cave's start (wrap.cpp's common_ready) */
static int common_ready(void)
{
    if (!g_cave_used) g_cave_used = mhfu_wrap_emit_common(g_cave, CAVE_WORDS, HOST_CAVE);
    return g_cave_used != 0;
}

extern "C" uint32_t mhfu_wrap_build(const mhfu_wrap_t *wrapper)
{
    if (!common_ready()) return 0;
    const uint32_t base = HOST_CAVE + 4u * (uint32_t)g_cave_used;
    int word_count = mhfu_wrap_emit(g_cave + g_cave_used, CAVE_WORDS - g_cave_used, base, HOST_CAVE,
                                    wrapper);
    if (!word_count) return 0;
    g_cave_used += word_count;
    return g_last_wrapper = base;
}

/* emitted as for the cave: a wrapper's words are the same anywhere in its 256 MB region */
extern "C" int mhfu_wrap_build_at(uint32_t *out, const mhfu_wrap_t *wrapper)
{
    if (!out || !common_ready()) return 0;
    return mhfu_wrap_emit(out, MHFU_WRAP_WORDS, HOST_CAVE, HOST_CAVE, wrapper);
}

extern "C" void host_reset(void)
{
    memset(g_mem, 0, sizeof(g_mem));
    memset(g_cave, 0, sizeof(g_cave));
    g_log_count = 0;
    g_cave_used = 0;
    g_last_wrapper = 0;
}

extern "C" uint32_t host_peek(uint32_t addr) { return *mhfu_host_word(addr); }
extern "C" void host_poke(uint32_t addr, uint32_t value) { *mhfu_host_word(addr) = value; }
extern "C" uint32_t host_last_wrapper(void) { return g_last_wrapper; }

/* the cave's words: where they are emitted for, and how many there are */
extern "C" uint32_t host_cave(const uint32_t **words)
{
    *words = g_cave;
    return HOST_CAVE;
}
extern "C" int host_cave_used(void) { return g_cave_used; }

/* how many lines logged since the last drain contain needle; then forgets them */
extern "C" int host_log_drain(const char *needle)
{
    int count = 0;
    for (int position = 0; position < g_log_count && position < 64; position++)
        if (strstr(g_log[position], needle)) count++;
    g_log_count = 0;
    return count;
}
