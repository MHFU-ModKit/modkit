/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* AI events for monsters on the generic AI engine: priority chains where each handler gets
 * the previous one's value and returns the value to forward (the input unchanged abstains).
 *
 * A big monster runs on two channels. These hooks reach the ANIMATION channel: the executor
 * (MHFU_ACTION_EXECUTOR) picks the clip its body slots play. The MOVE, with its hitbox and
 * damage, is ENTITY.MAIN_STATE / SUB_STATE, written by MHFU_ACT_SET; forcing an animation
 * does not change what an attack does. */
#ifndef MHFU_AI_H
#define MHFU_AI_H

#include <stdint.h>
#include "events.h"

#ifdef __cplusplus
extern "C" {
#endif

/* --- contexts and handlers, one pair per event ---------------------------------------- */

/* on_ai_overlay_loaded, postfix on MHFU_OVERLAY_LOAD_CALL: the overlay's bytes are in RAM and
 * not yet translated, the window to patch overlay code. Observe only. */
typedef struct {
    uint32_t dest;    /* MHFU_AI_OVERLAY */
    uint32_t src;     /* 0: not introspectable */
    uint32_t size;
} mhfu_ai_overlay_loaded_ctx_t;
typedef void (*mhfu_ai_overlay_loaded_cb_t)(const mhfu_ai_overlay_loaded_ctx_t *ctx);

/* on_bigmonster_action, entry detour on the shared executor (MHFU_ACTION_EXECUTOR): return
 * the action id to run. The engine fans the one id out to every body slot, so any valid id
 * is coherent. Check monster_type, since other entities use the executor too. */
typedef struct {
    uint32_t entity_ptr;
    uint8_t  monster_type;
    uint16_t action_id;
} mhfu_bigmonster_action_ctx_t;
typedef uint32_t (*mhfu_bigmonster_action_cb_t)(
    const mhfu_bigmonster_action_ctx_t *ctx, uint32_t action_id);

/* Spawn, death and damage come from the 5 Hz registry poll; big monsters only. */
typedef struct {
    uint32_t entity_ptr;
    int      slot;          /* registry slot, 1..20 */
    uint8_t  monster_type;
    uint8_t  _pad[3];
    uint16_t initial_hp;
} mhfu_bigmonster_spawn_ctx_t;

typedef struct {
    uint32_t entity_ptr;
    int      slot;
    uint8_t  monster_type;
    uint8_t  _pad[3];
} mhfu_bigmonster_death_ctx_t;

/* An HP drop between two polls: hits inside one poll add up, and the engine's own flinch has
 * already happened (intercept that with on_bigmonster_action). For reacting to being hit. */
typedef struct {
    uint32_t entity_ptr;
    int      slot;
    uint8_t  monster_type;
    uint8_t  _pad[3];
    uint16_t hp;            /* after the drop */
    uint16_t prev_hp;       /* at the previous poll */
    uint16_t amount;        /* prev_hp - hp, > 0 */
    uint16_t _pad2;
} mhfu_bigmonster_damaged_ctx_t;

typedef void (*mhfu_bigmonster_spawn_cb_t)(const mhfu_bigmonster_spawn_ctx_t *ctx);
typedef void (*mhfu_bigmonster_death_cb_t)(const mhfu_bigmonster_death_ctx_t *ctx);
typedef void (*mhfu_bigmonster_damaged_cb_t)(const mhfu_bigmonster_damaged_ctx_t *ctx);

/* --- registration (events.h): higher priority runs first, ties in registration order --- */

static inline mhfu_hook_rc_t mhfu_on_ai_overlay_loaded(
    mhfu_ai_overlay_loaded_cb_t callback, int priority, const char *owner) {
    return mhfu_event_on(MHFU_EVENT_AI_OVERLAY_LOADED, (mhfu_event_fn_t)callback, priority, owner);
}
static inline mhfu_hook_rc_t mhfu_on_bigmonster_action(
    mhfu_bigmonster_action_cb_t callback, int priority, const char *owner) {
    return mhfu_event_on(MHFU_EVENT_BIGMONSTER_ACTION, (mhfu_event_fn_t)callback, priority, owner);
}
static inline mhfu_hook_rc_t mhfu_on_bigmonster_spawn(
    mhfu_bigmonster_spawn_cb_t callback, int priority, const char *owner) {
    return mhfu_event_on(MHFU_EVENT_BIGMONSTER_SPAWN, (mhfu_event_fn_t)callback, priority, owner);
}
static inline mhfu_hook_rc_t mhfu_on_bigmonster_death(
    mhfu_bigmonster_death_cb_t callback, int priority, const char *owner) {
    return mhfu_event_on(MHFU_EVENT_BIGMONSTER_DEATH, (mhfu_event_fn_t)callback, priority, owner);
}
static inline mhfu_hook_rc_t mhfu_on_bigmonster_damaged(
    mhfu_bigmonster_damaged_cb_t callback, int priority, const char *owner) {
    return mhfu_event_on(MHFU_EVENT_BIGMONSTER_DAMAGED, (mhfu_event_fn_t)callback, priority, owner);
}

/* Runs poll on the registry poll thread before each pass of the damage and death edges; for a
 * carried module's init. 0, or -1 when all 4 places are taken. */
int mhfu_ai_add_poll(void (*poll)(void));

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_AI_H */
