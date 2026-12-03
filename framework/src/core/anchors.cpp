/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The quest-event anchors: detours on two EBOOT stores that raise QUEST_BEGINNING and
 * QUEST_ENTERED through the event registry. */
#include <pspthreadman.h>

#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "internal.h"
#include "hooks.gen.h"

static const char *const OWNER = "mhfu_events";

typedef struct {
    mhfu_hook_id_t id;
    mhfu_wrap_fn   pre;
    int            last_status;   /* the last patch's; a failure is logged when it changes */
} anchor_t;

static anchor_t g_anchors[] = {
    {MHFU_HOOK_QUEST_BEGINNING, mhfu_event_dispatch_quest_beginning, 1},
    {MHFU_HOOK_QUEST_ENTERED,   mhfu_event_dispatch_quest_entered,   1},
};
#define N_ANCHORS ((int)(sizeof(g_anchors) / sizeof(g_anchors[0])))

/* both anchors hold their displaced words */
static int resident(void)
{
    for (int index = 0; index < N_ANCHORS; index++)
        if (!mhfu_hook_pristine(g_anchors[index].id, 0)) return 0;
    return 1;
}

static void patch(anchor_t *anchor)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .pre = anchor->pre};
    int status = mhfu_hook_install(anchor->id, &target);
    if (status == MHFU_HOOK_OK || status != anchor->last_status)
        mhfu_log("[events] anchor @0x%08lx rc=%d",
                 (unsigned long)mhfu_hook_address(anchor->id, 0), status);
    anchor->last_status = status;
}

/* Waits until the EBOOT is resident at both anchors, installs, then watches forever and
 * re-patches an anchor whose displaced words are back, reusing its wrapper. */
extern "C" int mhfu_event_install_thread(SceSize args, void *argp)
{
    (void)args; (void)argp;
    for (int attempt = 0;; attempt++) {
        if (attempt >= 600) {
            mhfu_log("[events] anchors never became resident; quest events are off");
            return 0;
        }
        mhfu_status_beat(MHFU_FW_THREAD_FRAMEWORK);
        if (resident()) {
            sceKernelDelayThread(500 * 1000);
            if (resident()) break;
        }
        sceKernelDelayThread(100 * 1000);
    }
    for (int index = 0; index < N_ANCHORS; index++) patch(&g_anchors[index]);
    for (;;) {
        sceKernelDelayThread(500 * 1000);
        mhfu_status_beat(MHFU_FW_THREAD_FRAMEWORK);
        for (int index = 0; index < N_ANCHORS; index++)
            if (mhfu_hook_pristine(g_anchors[index].id, 0)) patch(&g_anchors[index]);
    }
    return 0;
}
