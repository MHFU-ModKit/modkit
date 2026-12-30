/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.on_bigmonster_<event> over the monster events (mhfu/monster_events.h); declared in
 * meta/monster-ai.d.lua. */
#include "mhfu/events.h"
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "mhfu/monster_events.h"
#include "lua_host.h"

#define KINDS MHFU_MONSTER_KINDS

/* a handler's registry reference per kind; constant-initialized, so the PRX runs no constructor */
struct Ref { int reference = LUA_NOREF; };
static Ref kind_handler[KINDS];

static const char *const *const event_names = mhfu_monster_event_names;

/* the mhfu.MonsterEvent table */
static int push_event(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_monster_event_ctx_t *context = (const mhfu_monster_event_ctx_t *)request->context;
    const mhfu_monster_event_t *event = &context->ev;
    lua_createtable(L, 0, 11);
    mhfu_lua_set_int(L, "entity", (lua_Integer)event->entity);
    lua_pushstring(L, event_names[event->kind - MHFU_MONSTER_NOTICED]);
    lua_setfield(L, -2, "kind");
    mhfu_lua_set_int(L, "frame", (lua_Integer)event->frame);
    mhfu_lua_set_int(L, "usec", (lua_Integer)event->usec);
    mhfu_lua_set_int(L, "delay", (lua_Integer)context->delay);
    mhfu_lua_set_int(L, "main", event->main_state);
    mhfu_lua_set_int(L, "sub", event->sub_state);
    mhfu_lua_set_int(L, "data", event->data);
    if (event->part != MHFU_MONSTER_NO_PART) mhfu_lua_set_int(L, "part", event->part);
    return 1;
}

static void tramp(const mhfu_monster_event_ctx_t *context)
{
    int kind_index = context->ev.kind - MHFU_MONSTER_NOTICED;
    if (kind_index < 0 || kind_index >= KINDS) return;
    mhfu_lua_fire(event_names[kind_index], &kind_handler[kind_index].reference, push_event,
                  context, 0);
}

/* fn at stack index 1 replaces the kind's handler; the trampoline subscribes once */
static int subscribe(lua_State *L, int kind)
{
    int kind_index = kind - MHFU_MONSTER_NOTICED;
    luaL_checktype(L, 1, LUA_TFUNCTION);
    if (kind_handler[kind_index].reference != LUA_NOREF)
        luaL_unref(L, LUA_REGISTRYINDEX, kind_handler[kind_index].reference);
    lua_pushvalue(L, 1);
    kind_handler[kind_index].reference = luaL_ref(L, LUA_REGISTRYINDEX);
    mhfu_event_id_t id = (mhfu_event_id_t)(MHFU_EVENT_BIGMONSTER_NOTICED + kind_index);
    mhfu_hook_rc_t result = mhfu_on_monster_event(id, tramp, (int)luaL_optinteger(L, 2, 0),
                                              MHFU_LUA_HOST_ID);
    if (result != MHFU_HOOK_OK)
        mhfu_log("[lua_host] mhfu.on_bigmonster_%s: not subscribed (rc=%d)",
                 event_names[kind_index], (int)result);
    return 0;
}

int lb_on_bigmonster_noticed(lua_State *L)        { return subscribe(L, MHFU_MONSTER_NOTICED); }
int lb_on_bigmonster_combat_entered(lua_State *L) { return subscribe(L, MHFU_MONSTER_COMBAT_ENTERED); }
int lb_on_bigmonster_combat_left(lua_State *L)    { return subscribe(L, MHFU_MONSTER_COMBAT_LEFT); }
int lb_on_bigmonster_flinch(lua_State *L)         { return subscribe(L, MHFU_MONSTER_FLINCH); }
int lb_on_bigmonster_part_broken(lua_State *L)    { return subscribe(L, MHFU_MONSTER_PART_BROKEN); }
int lb_on_bigmonster_tail_cut(lua_State *L)       { return subscribe(L, MHFU_MONSTER_TAIL_CUT); }
int lb_on_bigmonster_enraged(lua_State *L)        { return subscribe(L, MHFU_MONSTER_ENRAGED); }
int lb_on_bigmonster_calmed(lua_State *L)         { return subscribe(L, MHFU_MONSTER_CALMED); }

/* mhfu.MonsterState of ent, nil for none */
int lb_monster_state(lua_State *L)
{
    mhfu_monster_state_t state;
    if (!mhfu_monster_state((uint32_t)luaL_checkinteger(L, 1), &state)) {
        lua_pushnil(L);
        return 1;
    }
    lua_createtable(L, 0, 9);
    lua_pushboolean(L, state.aware);    lua_setfield(L, -2, "aware");
    lua_pushboolean(L, state.combat);   lua_setfield(L, -2, "combat");
    lua_pushboolean(L, state.noticing); lua_setfield(L, -2, "noticing");
    lua_pushboolean(L, state.dead);     lua_setfield(L, -2, "dead");
    lua_pushboolean(L, state.severed);  lua_setfield(L, -2, "severed");
    mhfu_lua_set_int(L, "main", state.main_state);
    mhfu_lua_set_int(L, "sub", state.sub_state);
    mhfu_lua_set_int(L, "flinched", state.flinched);
    mhfu_lua_set_int(L, "broken", state.broken);
    return 1;
}

/* the block (struct MONSTER_EVENTS), for a debugger */
int lb_monster_events_block(lua_State *L)
{
    lua_pushinteger(L, (lua_Integer)(uintptr_t)mhfu_monster_events());
    return 1;
}
