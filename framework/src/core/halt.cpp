/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* abort() and a failed assert: newlib's end the whole game, and pull its stdio in. These log and
 * park the thread. */
#include <pspthreadman.h>
#include <stdlib.h>

#include "mhfu/log.h"

extern "C" void abort(void)
{
    mhfu_log("[framework] abort");
    for (;;) sceKernelSleepThread();
}

extern "C" void __assert_func(const char *file, int line, const char *function, const char *text)
{
    mhfu_log("[framework] %s:%d %s: assert(%s) failed", file, line, function ? function : "?", text);
    abort();
}
