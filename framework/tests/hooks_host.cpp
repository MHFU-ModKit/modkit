/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Host stand-ins for hooks.cpp's PSP side: game memory is a word array, the log a counter per
 * line, and a built wrapper a fresh address. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "internal.h"

#define MEM_WORDS 0x1000

static uint32_t g_mem[MEM_WORDS];
static char     g_log[64][160];
static int      g_log_count;
static uint32_t g_next_wrapper = 0x8000;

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

extern "C" uint32_t mhfu_wrap_build(const mhfu_wrap_t *wrapper)
{
    (void)wrapper;
    g_next_wrapper += 0x80;
    return g_next_wrapper;
}

extern "C" void host_reset(void)
{
    memset(g_mem, 0, sizeof(g_mem));
    g_log_count = 0;
    g_next_wrapper = 0x8000;
}

extern "C" uint32_t host_peek(uint32_t addr) { return *mhfu_host_word(addr); }
extern "C" void host_poke(uint32_t addr, uint32_t value) { *mhfu_host_word(addr) = value; }
extern "C" uint32_t host_last_wrapper(void) { return g_next_wrapper; }

/* how many lines logged since the last drain contain needle; then forgets them */
extern "C" int host_log_drain(const char *needle)
{
    int count = 0;
    for (int position = 0; position < g_log_count && position < 64; position++)
        if (strstr(g_log[position], needle)) count++;
    g_log_count = 0;
    return count;
}
