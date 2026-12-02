/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Framework log (mhfu/log.h), written to ms0 only while the savedata utility cannot be running. */
#include <pspiofilemgr.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "host.gen.h"
#include "mhfu/log.h"
#include "mhfu/world.h"

static SceUID g_log_file = -1;

/* Lines logged while ms0 is not safe are held here and flushed on the next safe write or
 * mhfu_log_flush_held; overflow is counted. */
#define EARLY_CAP MHFU_HOST_LOG_HELD
static char     g_early[EARLY_CAP];
static unsigned g_early_length;
static unsigned g_early_dropped;

static void stash(const char *line, int length)
{
    if (g_early_length + (unsigned)length + 1u >= EARLY_CAP) { g_early_dropped++; return; }
    memcpy(g_early + g_early_length, line, (size_t)length);
    g_early_length += (unsigned)length;
    g_early[g_early_length++] = '\n';
}

static void flush_early(void)
{
    if (!g_early_length) return;
    unsigned held = g_early_length, dropped = g_early_dropped;
    g_early_length = 0;                       /* before the writes: they re-enter */
    g_early_dropped = 0;
    static const char header[] = "--- held until ms0 was safe ---\n";
    sceIoWrite(g_log_file, header, sizeof(header) - 1);
    sceIoWrite(g_log_file, g_early, held);
    if (dropped) {
        char tail[80];
        int written = snprintf(tail, sizeof(tail), "--- %u more held line(s) did not fit ---\n",
                         dropped);
        if (written > 0) sceIoWrite(g_log_file, tail, (size_t)written);
    }
}

static int open_log(void)
{
    if (g_log_file < 0) {
        g_log_file = sceIoOpen(
            "ms0:/PSP/PLUGINS/mhfu_framework/framework.log",
            PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0666);
    }
    return g_log_file >= 0;
}

extern "C" void mhfu_log(const char *fmt, ...)
{
    char line[MHFU_HOST_LOG_LINE + 1];
    va_list args;
    va_start(args, fmt);
    int length = vsnprintf(line, sizeof(line), fmt, args);
    va_end(args);
    if (length <= 0) return;
    if (length > (int)sizeof(line) - 1) length = (int)sizeof(line) - 1;

    /* No ms0 access at all outside gameplay: the savedata utility shares the non-reentrant
     * Memory Stick driver, and writing during a load or save freezes the PSP. */
    if (!mhfu_world_ms0_io_safe()) { stash(line, length); return; }

    if (open_log()) {
        flush_early();
        sceIoWrite(g_log_file, line, (size_t)length);
        sceIoWrite(g_log_file, "\n", 1);
    }
}

extern "C" void mhfu_log_flush_held(void)
{
    if (open_log()) flush_early();
}

extern "C" void mhfu_log_close(void)
{
    if (g_log_file >= 0) { sceIoClose(g_log_file); g_log_file = -1; }
}
