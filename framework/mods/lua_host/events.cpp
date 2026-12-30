/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The event bridge: each mhfu.on_<event> (lua/meta/mhfu.d.lua) stores fn and subscribes a C
 * trampoline (owner lua_host), which runs fn on the exec thread (marshal.h). */
#include "mhfu/ai.h"
#include "mhfu/events.h"
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "lua_host.h"

static int quest_ref   = LUA_NOREF;       /* registry ref to the Lua handler */
static int spawn_ref   = LUA_NOREF;
static int death_ref   = LUA_NOREF;
static int damaged_ref = LUA_NOREF;
static int overlay_ref = LUA_NOREF;
static int slot_ref    = LUA_NOREF;
static int input_ref   = LUA_NOREF;
static int decided_ref = LUA_NOREF;
static int action_ref  = LUA_NOREF;

/* Replace the stored ref with the function at stack index 1; this is what makes a
 * hot reload rebind the running hooks to the fresh closures. */
static void store_ref(lua_State *L, int *slot)
{
    luaL_checktype(L, 1, LUA_TFUNCTION);
    if (*slot != LUA_NOREF) luaL_unref(L, LUA_REGISTRYINDEX, *slot);
    lua_pushvalue(L, 1);
    *slot = luaL_ref(L, LUA_REGISTRYINDEX);
}

/* An error's text without converting it: a conversion allocates, which may fail. */
static const char *err_text(lua_State *L)
{
    return lua_type(L, -1) == LUA_TSTRING ? lua_tostring(L, -1) : "(not a string)";
}

/* ---- an event's way into Lua ---- */

/* Under lua_pcall, so an allocation failure is an error, not a panic that would park the exec
 * thread with the event's thread still waiting. */
static int run_request(lua_State *L)
{
    mhfu_lua_req_t *request = (mhfu_lua_req_t *)lua_touserdata(L, 1);
    lua_rawgeti(L, LUA_REGISTRYINDEX, *request->handler);
    lua_call(L, request->push(L, request), 1);
    if (lua_isnumber(L, -1)) request->output = (uint32_t)lua_tointeger(L, -1);
    return 0;
}

void mhfu_lua_serve(mhfu_lua_req_t *request)
{
    if (!mhfu_lua_enter()) return;
    lua_State *L = mhfu_lua_vm;
    lua_pushcfunction(L, run_request);
    lua_pushlightuserdata(L, request);
    if (lua_pcall(L, 1, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] %s err: %s", request->event, err_text(L));
        lua_pop(L, 1);
        request->output = request->input;
    }
    mhfu_lua_leave();
}

uint32_t mhfu_lua_fire(const char *event, const int *handler, mhfu_lua_push_fn push,
                       const void *context, uint32_t input)
{
    if (*handler == LUA_NOREF) return input;
    mhfu_lua_req_t request;
    request.event   = event;
    request.handler = handler;
    request.push    = push;
    request.context = context;
    request.input   = input;
    return mhfu_lua_marshal(&request);
}

/* ---- trampolines, each after its handler's arguments ---- */

void mhfu_lua_set_int(lua_State *L, const char *name, lua_Integer value)
{
    lua_pushinteger(L, value);
    lua_setfield(L, -2, name);
}

/* the picker's ctx table (mhfu.PickCtx) */
static void push_pick(lua_State *L, uint32_t entity, uint8_t type, uint8_t slot, uint16_t input)
{
    lua_createtable(L, 0, 4);
    mhfu_lua_set_int(L, "entity", (lua_Integer)entity);
    mhfu_lua_set_int(L, "type", type);
    mhfu_lua_set_int(L, "slot", slot);
    mhfu_lua_set_int(L, "input", input);
}

static int push_decided(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_action_decided_ctx_t *ctx =
        (const mhfu_bigmonster_action_decided_ctx_t *)request->context;
    push_pick(L, ctx->entity_ptr, ctx->monster_type, ctx->slot, ctx->vt8_input);
    lua_pushinteger(L, (lua_Integer)request->input);
    return 2;
}

static uint32_t tramp_decided(const mhfu_bigmonster_action_decided_ctx_t *ctx,
                              uint32_t engine_value)
{
    return mhfu_lua_fire("action_decided", &decided_ref, push_decided, ctx, engine_value);
}

static int push_input(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_action_input_ctx_t *ctx =
        (const mhfu_bigmonster_action_input_ctx_t *)request->context;
    push_pick(L, ctx->entity_ptr, ctx->monster_type, ctx->slot, (uint16_t)request->input);
    return 1;
}

static uint16_t tramp_input(const mhfu_bigmonster_action_input_ctx_t *ctx, uint16_t current)
{
    return (uint16_t)mhfu_lua_fire("action_input", &input_ref, push_input, ctx, current);
}

static int push_action(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_action_ctx_t *ctx =
        (const mhfu_bigmonster_action_ctx_t *)request->context;
    lua_createtable(L, 0, 3);
    mhfu_lua_set_int(L, "entity", (lua_Integer)ctx->entity_ptr);
    mhfu_lua_set_int(L, "type", ctx->monster_type);
    mhfu_lua_set_int(L, "action_id", (lua_Integer)request->input);
    return 1;
}

/* fires at the executor's entry */
static uint32_t tramp_action(const mhfu_bigmonster_action_ctx_t *ctx, uint32_t a1)
{
    return mhfu_lua_fire("action", &action_ref, push_action, ctx, a1);
}

static int push_slot(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_slot_picked_ctx_t *ctx =
        (const mhfu_bigmonster_slot_picked_ctx_t *)request->context;
    lua_createtable(L, 0, 4);
    mhfu_lua_set_int(L, "entity", (lua_Integer)ctx->entity_ptr);
    mhfu_lua_set_int(L, "type", ctx->monster_type);
    mhfu_lua_set_int(L, "slot", ctx->original_slot);
    mhfu_lua_set_int(L, "count", ctx->action_count);
    lua_pushinteger(L, (lua_Integer)request->input);
    return 2;
}

static uint8_t tramp_slot(const mhfu_bigmonster_slot_picked_ctx_t *ctx, uint8_t current)
{
    uint32_t picked = mhfu_lua_fire("slot_picked", &slot_ref, push_slot, ctx, current);
    return picked < ctx->action_count ? (uint8_t)picked : current;   /* else a crash */
}

static int push_nothing(lua_State *, const mhfu_lua_req_t *) { return 0; }

static void tramp_overlay(const mhfu_ai_overlay_loaded_ctx_t *ctx)
{
    mhfu_lua_fire("overlay_loaded", &overlay_ref, push_nothing, ctx, 0);
}

static int push_spawn(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_spawn_ctx_t *ctx = (const mhfu_bigmonster_spawn_ctx_t *)request->context;
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->slot);
    lua_pushinteger(L, ctx->initial_hp);
    return 4;
}

static void tramp_spawn(const mhfu_bigmonster_spawn_ctx_t *ctx)
{
    mhfu_lua_fire("spawn", &spawn_ref, push_spawn, ctx, 0);
}

static int push_death(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_death_ctx_t *ctx = (const mhfu_bigmonster_death_ctx_t *)request->context;
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->slot);
    return 3;
}

static void tramp_death(const mhfu_bigmonster_death_ctx_t *ctx)
{
    mhfu_lua_fire("death", &death_ref, push_death, ctx, 0);
}

static int push_damaged(lua_State *L, const mhfu_lua_req_t *request)
{
    const mhfu_bigmonster_damaged_ctx_t *ctx =
        (const mhfu_bigmonster_damaged_ctx_t *)request->context;
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->amount);
    lua_pushinteger(L, ctx->hp);
    lua_pushinteger(L, ctx->slot);
    return 5;
}

static void tramp_damaged(const mhfu_bigmonster_damaged_ctx_t *ctx)
{
    mhfu_lua_fire("damaged", &damaged_ref, push_damaged, ctx, 0);
}

static int push_quest(lua_State *L, const mhfu_lua_req_t *request)
{
    lua_pushinteger(L, (lua_Integer)((const mhfu_quest_ctx_t *)request->context)->quest);
    return 1;
}

static void tramp_quest(const mhfu_quest_ctx_t *ctx)
{
    mhfu_lua_fire("quest_targets_building", &quest_ref, push_quest, ctx, 0);
}

/* ---- the registrars ---- */

static int prio(lua_State *L) { return (int)luaL_optinteger(L, 2, 0); }

static void check(const char *api, mhfu_hook_rc_t result)
{
    if (result != MHFU_HOOK_OK) mhfu_log("[lua_host] mhfu.%s: not subscribed (rc=%d)", api, (int)result);
}

int lb_on_quest_targets_building(lua_State *L)
{
    store_ref(L, &quest_ref);
    check("on_quest_targets_building",
          mhfu_on_quest_targets_building(tramp_quest, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_spawn(lua_State *L)
{
    store_ref(L, &spawn_ref);
    check("on_bigmonster_spawn", mhfu_on_bigmonster_spawn(tramp_spawn, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_death(lua_State *L)
{
    store_ref(L, &death_ref);
    check("on_bigmonster_death", mhfu_on_bigmonster_death(tramp_death, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_damaged(lua_State *L)
{
    store_ref(L, &damaged_ref);
    check("on_bigmonster_damaged",
          mhfu_on_bigmonster_damaged(tramp_damaged, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_ai_overlay_loaded(lua_State *L)
{
    store_ref(L, &overlay_ref);
    check("on_ai_overlay_loaded",
          mhfu_on_ai_overlay_loaded(tramp_overlay, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_slot_picked(lua_State *L)
{
    store_ref(L, &slot_ref);
    check("on_bigmonster_slot_picked",
          mhfu_on_bigmonster_slot_picked(tramp_slot, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_action_input(lua_State *L)
{
    store_ref(L, &input_ref);
    check("on_bigmonster_action_input",
          mhfu_on_bigmonster_action_input(tramp_input, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_action_decided(lua_State *L)
{
    store_ref(L, &decided_ref);
    check("on_bigmonster_action_decided",
          mhfu_on_bigmonster_action_decided(tramp_decided, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
int lb_on_bigmonster_action(lua_State *L)
{
    store_ref(L, &action_ref);
    check("on_bigmonster_action",
          mhfu_on_bigmonster_action(tramp_action, prio(L), MHFU_LUA_HOST_ID));
    return 0;
}
