/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The deferred thread: lands queued code patches on the JIT-cold screens (title, menu). */
#include <pspthreadman.h>

#include "mhfu/world.h"
#include "internal.h"

extern "C" int mhfu_hook_deferred_thread(SceSize args, void *argp)
{
    (void)args; (void)argp;
    for (;;) {
        sceKernelDelayThread(100 * 1000);   /* 10 Hz */
        mhfu_status_beat(MHFU_FW_THREAD_DEFERRED);
        uint8_t screen = mhfu_world_screen_state();
        if (screen == MHFU_WORLD_SCREEN_MENU || screen == MHFU_WORLD_SCREEN_TITLE)
            mhfu_hook_land_queued();
    }
    return 0;
}
