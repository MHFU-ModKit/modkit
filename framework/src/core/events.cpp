/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The event registry (mhfu/events.h): each event's callbacks with their owners, highest
 * priority first, and the hook each event needs, installed for its first subscriber.
 * Writers change a table with thread dispatch suspended, so a write is atomic on the one
 * CPU; readers copy it lock-free and copy again when a write landed meanwhile. Free of PSP
 * headers under MHFU_HOST, for the host test. */
#include <string.h>

#include "mhfu/events.h"
#include "mhfu/log.h"
#include "internal.h"

/* ThreadManForUser, not the interrupt calls: Kernel_Library would split across the link's
 * two passes over libpspuser and leave libc's imports from it unbound. */
#ifndef MHFU_HOST
#include <pspthreadman.h>
static int  no_switch(void)  { return sceKernelSuspendDispatchThread(); }
static void switch_on(int state) { sceKernelResumeDispatchThread(state); }
static void nap(void)        { sceKernelDelayThread(1000); }
#else
static int  no_switch(void)  { return 0; }
static void switch_on(int)   {}
static void nap(void)        {}
#endif

#define BARRIER() __asm__ __volatile__("" ::: "memory")

enum { INST_NONE, INST_BUSY, INST_DONE };

typedef struct {
    mhfu_handler_t    handlers[MHFU_EVENT_MAX_HANDLERS];
    volatile int      count;
    volatile uint32_t seq;    /* bumped by every write */
    volatile int      inst;
} event_t;

static event_t g_events[MHFU_EVENT_COUNT_];

static int valid(mhfu_event_id_t id) { return (unsigned)id < (unsigned)MHFU_EVENT_COUNT_; }

/* The hook an event needs; 0 when there is none or it is in place, <0 when it failed. The
 * quest anchors and the registry poll run from boot. An installer may subscribe to other
 * events, never to its own. */
static int install(mhfu_event_id_t id)
{
    switch (id) {
    case MHFU_EVENT_QUEST_TARGETS_BUILDING:    return mhfu_quest_install_targets();
    case MHFU_EVENT_AI_OVERLAY_LOADED:         return mhfu_ai_install_overlay_loaded();
    case MHFU_EVENT_BIGMONSTER_SLOT_PICKED:    return mhfu_ai_install_slot_picked();
    case MHFU_EVENT_BIGMONSTER_ACTION_INPUT:
    case MHFU_EVENT_BIGMONSTER_ACTION_DECIDED: return mhfu_ai_install_picker();
    case MHFU_EVENT_BIGMONSTER_AI_STEP:        return mhfu_ai_install_ai_step();
    case MHFU_EVENT_BIGMONSTER_ACTION:         return mhfu_ai_install_action();
    default:                                   return 0;
    }
}

/* Runs id's installer until one succeeds; a second thread waits for the first. */
static int install_once(mhfu_event_id_t id)
{
    event_t *event = &g_events[id];
    for (;;) {
        int guard = no_switch();
        int install_state = event->inst;
        if (install_state == INST_NONE) event->inst = INST_BUSY;
        switch_on(guard);
        if (install_state == INST_DONE) return 0;
        if (install_state == INST_NONE) break;
        nap();
    }
    int status = install(id);
    event->inst = status < 0 ? INST_NONE : INST_DONE;
    if (status < 0) mhfu_log("[events] event %d: hook not installed (rc=%d)", (int)id, status);
    return status < 0 ? -1 : 0;
}

/* Called with dispatch suspended. */
static int index_of(const event_t *event, mhfu_event_fn_t callback, const char *owner)
{
    for (int slot = 0; slot < event->count; slot++)
        if (event->handlers[slot].callback == callback && strcmp(event->handlers[slot].owner, owner) == 0) return slot;
    return -1;
}

static mhfu_hook_rc_t insert(event_t *event, mhfu_event_fn_t callback, int priority, const char *owner)
{
    if (index_of(event, callback, owner) >= 0) return MHFU_HOOK_OK;
    if (event->count >= MHFU_EVENT_MAX_HANDLERS) return MHFU_HOOK_NOSPACE;
    int pos = event->count;
    while (pos > 0 && event->handlers[pos - 1].priority < priority) {   /* after equal priorities */
        event->handlers[pos] = event->handlers[pos - 1];
        pos--;
    }
    event->handlers[pos].callback = callback;
    event->handlers[pos].priority = priority;
    event->handlers[pos].owner = owner;
    event->count = event->count + 1;
    event->seq = event->seq + 1;
    return MHFU_HOOK_OK;
}

static void remove_owner(event_t *event, const char *owner)
{
    int kept = 0;
    for (int slot = 0; slot < event->count; slot++)
        if (strcmp(event->handlers[slot].owner, owner) != 0) event->handlers[kept++] = event->handlers[slot];
    if (kept == event->count) return;
    event->count = kept;
    event->seq = event->seq + 1;
}

extern "C" {

mhfu_hook_rc_t mhfu_event_on(mhfu_event_id_t id, mhfu_event_fn_t callback, int priority,
                             const char *owner)
{
    if (!valid(id) || !callback || !owner || !*owner) return MHFU_HOOK_BADARG;
    event_t *event = &g_events[id];

    int guard = no_switch();
    int dup  = index_of(event, callback, owner) >= 0;
    int full = event->count >= MHFU_EVENT_MAX_HANDLERS;
    switch_on(guard);
    if (dup) return MHFU_HOOK_OK;
    if (full) return MHFU_HOOK_NOSPACE;
    if (install_once(id) != 0) return MHFU_HOOK_CONFLICT;

    guard = no_switch();
    mhfu_hook_rc_t status = insert(event, callback, priority, owner);
    switch_on(guard);
    return status;
}

void mhfu_event_release(const char *owner)
{
    if (!owner) return;
    for (int event_id = 0; event_id < MHFU_EVENT_COUNT_; event_id++) {
        int guard = no_switch();
        remove_owner(&g_events[event_id], owner);
        switch_on(guard);
    }
}

int mhfu_event_handlers(mhfu_event_id_t id, mhfu_handler_t *out)
{
    if (!valid(id)) return 0;
    mhfu_status_event(id);   /* every dispatch starts here */
    const event_t *event = &g_events[id];
    for (;;) {
        uint32_t seq = event->seq;
        BARRIER();
        int count = event->count;
        for (int slot = 0; slot < count; slot++) out[slot] = event->handlers[slot];
        BARRIER();
        if (event->seq == seq) return count;
    }
}

int mhfu_event_count(mhfu_event_id_t id)
{
    return valid(id) ? g_events[id].count : 0;
}

void mhfu_event_fire(mhfu_event_id_t id, const void *ctx)
{
    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int count = mhfu_event_handlers(id, handlers);
    for (int slot = 0; slot < count; slot++) ((void (*)(const void *))handlers[slot].callback)(ctx);
}

} /* extern "C" */
