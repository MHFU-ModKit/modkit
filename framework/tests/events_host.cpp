/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Host stand-ins for lua_host's VM and the event registry: a script subscribes, and host_fire
 * raises an event on the calling thread. */
#include <cstdlib>
#include <cstring>

#include "../mods/lua_host/stack.h"
#include "internal.h"
#include "lua_host.h"
#include "marshal_host.h"
#include "mhfu/ai.h"
#include "mhfu/monster_events.h"

#define OTHER_STACK 0x1000   /* start_thread's (bootstrap.cpp) */

#ifndef LUA_EVENTS           /* the test's build names every declared event */
#define LUA_EVENTS
#endif
static const luaL_Reg k_events[] = { LUA_EVENTS { 0, 0 } };

lua_State *mhfu_lua_vm;

static mhfu_event_fn_t g_callbacks[MHFU_EVENT_COUNT_];

int mhfu_lua_enter(void)
{
    vm_enter();
    mhfu_lua_stack_floor((uintptr_t)__builtin_frame_address(0)
                         - (on_exec_thread() ? MHFU_LUA_STACK : OTHER_STACK));
    return 1;
}
void mhfu_lua_leave(void) { vm_leave(); }

static void *heap(void *, void *block, size_t, size_t size)
{
    if (size) return realloc(block, size);
    free(block);
    return nullptr;
}

extern "C" {

const char *const mhfu_monster_event_names[] = { MHFU_MONSTER_EVENT_KIND_NAMES, 0 };
int mhfu_monster_state(uint32_t, mhfu_monster_state_t *) { return 0; }
const volatile mhfu_monster_events_t *mhfu_monster_events(void) { return nullptr; }

mhfu_hook_rc_t mhfu_event_on(mhfu_event_id_t id, mhfu_event_fn_t callback, int, const char *)
{
    g_callbacks[id] = callback;
    return MHFU_HOOK_OK;
}

int host_open(void)
{
    mhfu_lua_vm = lua_newstate(heap, nullptr);
    luaL_requiref(mhfu_lua_vm, "_G", luaopen_base, 1);
    luaL_requiref(mhfu_lua_vm, "table", luaopen_table, 1);
    lua_newtable(mhfu_lua_vm);
    luaL_setfuncs(mhfu_lua_vm, k_events, 0);
    lua_setglobal(mhfu_lua_vm, "mhfu");
    return mhfu_lua_exec_start(mhfu_lua_serve);
}

/* What source returns or fails with, run with the stack a script loads on. */
const char *host_script(const char *source)
{
    static char answer[256];
    lua_State *L = mhfu_lua_vm;
    mhfu_lua_stack_floor(0);
    lua_settop(L, 0);
    if (luaL_loadstring(L, source) == LUA_OK) lua_pcall(L, 0, 1, 0);
    strncpy(answer, luaL_tolstring(L, -1, nullptr), sizeof(answer) - 1);
    return answer;
}

/* Raises event with fixed numbers and value as the engine's; returns the answer to an event
 * that takes one. */
uint32_t host_fire(int event, uint32_t value)
{
    const uint32_t ENTITY = 4096;
    const uint8_t  SPECIES = 75;
    mhfu_event_fn_t callback = g_callbacks[event];
    switch (event) {
    case MHFU_EVENT_QUEST_TARGETS_BUILDING: {
        mhfu_quest_ctx_t ctx = {MHFU_EVENT_QUEST_TARGETS_BUILDING, value};
        ((mhfu_quest_targets_cb_t)callback)(&ctx);
        return 0;
    }
    case MHFU_EVENT_AI_OVERLAY_LOADED:
        ((mhfu_ai_overlay_loaded_cb_t)callback)(nullptr);
        return 0;
    case MHFU_EVENT_BIGMONSTER_SLOT_PICKED: {
        mhfu_bigmonster_slot_picked_ctx_t ctx = {};
        ctx.entity_ptr = ENTITY; ctx.monster_type = SPECIES;
        ctx.original_slot = 1; ctx.action_count = 4;
        return ((mhfu_bigmonster_slot_picked_cb_t)callback)(&ctx, (uint8_t)value);
    }
    case MHFU_EVENT_BIGMONSTER_ACTION_INPUT: {
        mhfu_bigmonster_action_input_ctx_t ctx = {};
        ctx.entity_ptr = ENTITY; ctx.monster_type = SPECIES; ctx.slot = 2;
        return ((mhfu_bigmonster_action_input_cb_t)callback)(&ctx, (uint16_t)value);
    }
    case MHFU_EVENT_BIGMONSTER_ACTION_DECIDED: {
        mhfu_bigmonster_action_decided_ctx_t ctx = {ENTITY, SPECIES, 2, 1007};
        return ((mhfu_bigmonster_action_decided_cb_t)callback)(&ctx, value);
    }
    case MHFU_EVENT_BIGMONSTER_ACTION: {
        mhfu_bigmonster_action_ctx_t ctx = {ENTITY, SPECIES, (uint16_t)value};
        return ((mhfu_bigmonster_action_cb_t)callback)(&ctx, value);
    }
    case MHFU_EVENT_BIGMONSTER_SPAWN: {
        mhfu_bigmonster_spawn_ctx_t ctx = {ENTITY, 3, SPECIES, {}, 900};
        ((mhfu_bigmonster_spawn_cb_t)callback)(&ctx);
        return 0;
    }
    case MHFU_EVENT_BIGMONSTER_DEATH: {
        mhfu_bigmonster_death_ctx_t ctx = {ENTITY, 3, SPECIES, {}};
        ((mhfu_bigmonster_death_cb_t)callback)(&ctx);
        return 0;
    }
    case MHFU_EVENT_BIGMONSTER_DAMAGED: {
        mhfu_bigmonster_damaged_ctx_t ctx = {ENTITY, 3, SPECIES, {}, 880, 900, 20, 0};
        ((mhfu_bigmonster_damaged_cb_t)callback)(&ctx);
        return 0;
    }
    default: {
        mhfu_monster_event_ctx_t ctx = {};
        ctx.event_id = (mhfu_event_id_t)event;
        ctx.ev.entity = ENTITY;
        ctx.ev.kind = (uint8_t)(MHFU_MONSTER_NOTICED + event - MHFU_EVENT_BIGMONSTER_NOTICED);
        ctx.ev.part = 2; ctx.ev.main_state = 4; ctx.ev.sub_state = 1; ctx.ev.data = 6;
        ctx.ev.frame = 30; ctx.ev.usec = 500; ctx.delay = 40;
        ((mhfu_monster_event_cb_t)callback)(&ctx);
        return 0;
    }
    }
}

} /* extern "C" */
