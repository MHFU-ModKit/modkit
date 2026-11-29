/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The event bridge: each mhfu.on_<event> (lua/meta/mhfu.d.lua) stores fn and subscribes a C
 * trampoline (owner lua_host); game-thread events run their Lua on the exec thread (marshal.h). */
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

/* Push the picker ctx table (mhfu.PickCtx). */
static void push_action_ctx(lua_State *L, uint32_t entity, uint8_t type,
                            uint8_t slot, uint16_t input)
{
    lua_createtable(L, 0, 4);
    lua_pushinteger(L, (lua_Integer)entity);   lua_setfield(L, -2, "entity");
    lua_pushinteger(L, type);               lua_setfield(L, -2, "type");
    lua_pushinteger(L, slot);               lua_setfield(L, -2, "slot");
    lua_pushinteger(L, input);              lua_setfield(L, -2, "input");
}

/* ---- requests: game-thread events marshal, poll-thread events enter directly ---- */
enum { REQ_NONE = 0, REQ_INPUT, REQ_DECIDED, REQ_SLOT, REQ_OVERLAY, REQ_QUEST,
       REQ_ACTIONSEL };

static const char *const request_names[] = {
    "?", "action_input", "action_decided", "slot_picked", "overlay_loaded",
    "quest_targets_building", "action",
};

/* ---- one request's Lua, run by lua_pcall so an allocation failure is an error, not a
 * panic that would park the exec thread with the game thread still waiting ---- */

static int run_request(lua_State *L)
{
    mhfu_lua_req_t *request = (mhfu_lua_req_t *)lua_touserdata(L, 1);
    switch (request->kind) {
    case REQ_INPUT:
        lua_rawgeti(L, LUA_REGISTRYINDEX, input_ref);
        push_action_ctx(L, request->entity, request->mtype, request->slot, (uint16_t)request->input);
        lua_call(L, 1, 1);
        if (lua_isnumber(L, -1)) request->output = (uint16_t)lua_tointeger(L, -1);
        break;
    case REQ_DECIDED:
        lua_rawgeti(L, LUA_REGISTRYINDEX, decided_ref);
        push_action_ctx(L, request->entity, request->mtype, request->slot, request->aux);
        lua_pushinteger(L, (lua_Integer)request->input);
        lua_call(L, 2, 1);
        if (lua_isnumber(L, -1)) request->output = (uint32_t)lua_tointeger(L, -1);
        break;
    case REQ_ACTIONSEL:
        lua_rawgeti(L, LUA_REGISTRYINDEX, action_ref);
        lua_createtable(L, 0, 3);
        lua_pushinteger(L, (lua_Integer)request->entity); lua_setfield(L, -2, "entity");
        lua_pushinteger(L, request->mtype);               lua_setfield(L, -2, "type");
        lua_pushinteger(L, (lua_Integer)request->input);     lua_setfield(L, -2, "action_id");
        lua_call(L, 1, 1);
        if (lua_isnumber(L, -1)) request->output = (uint32_t)lua_tointeger(L, -1);
        break;
    case REQ_SLOT:
        lua_rawgeti(L, LUA_REGISTRYINDEX, slot_ref);
        lua_createtable(L, 0, 4);
        lua_pushinteger(L, (lua_Integer)request->entity); lua_setfield(L, -2, "entity");
        lua_pushinteger(L, request->mtype);               lua_setfield(L, -2, "type");
        lua_pushinteger(L, request->slot);                lua_setfield(L, -2, "slot");
        lua_pushinteger(L, request->aux);                 lua_setfield(L, -2, "count");
        lua_pushinteger(L, (lua_Integer)request->input);
        lua_call(L, 2, 1);
        if (lua_isnumber(L, -1)) {
            lua_Integer picked_slot = lua_tointeger(L, -1);
            if (picked_slot >= 0 && picked_slot < (lua_Integer)request->aux) request->output = (uint8_t)picked_slot;   /* else a crash */
        }
        break;
    case REQ_OVERLAY:
        lua_rawgeti(L, LUA_REGISTRYINDEX, overlay_ref);
        lua_call(L, 0, 0);
        break;
    case REQ_QUEST:
        lua_rawgeti(L, LUA_REGISTRYINDEX, quest_ref);
        lua_pushinteger(L, (lua_Integer)request->entity);
        lua_call(L, 1, 0);
        break;
    default:
        break;
    }
    return 0;
}

void mhfu_lua_serve(mhfu_lua_req_t *request)
{
    if (!mhfu_lua_enter()) return;
    lua_State *L = mhfu_lua_vm;
    lua_pushcfunction(L, run_request);
    lua_pushlightuserdata(L, request);
    if (lua_pcall(L, 1, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] %s err: %s", request_names[request->kind], err_text(L));
        lua_pop(L, 1);
        request->output = request->input;
    }
    mhfu_lua_leave();
}

static uint32_t marshal(int kind, uint32_t entity, uint8_t mtype,
                        uint8_t slot, uint16_t aux, uint32_t input_value)
{
    mhfu_lua_req_t request;
    request.kind   = kind;
    request.entity = entity;
    request.mtype  = mtype;
    request.slot   = slot;
    request.aux    = aux;
    request.input  = input_value;
    return mhfu_lua_marshal(&request);
}

/* ---- trampolines ---- */

static uint32_t tramp_decided(const mhfu_bigmonster_action_decided_ctx_t *ctx,
                              uint32_t engine_value)
{
    if (decided_ref == LUA_NOREF) return engine_value;
    return marshal(REQ_DECIDED, ctx->entity_ptr, ctx->monster_type, ctx->slot,
                   ctx->vt8_input, engine_value);
}

static uint16_t tramp_input(const mhfu_bigmonster_action_input_ctx_t *ctx, uint16_t current)
{
    if (input_ref == LUA_NOREF) return current;
    return (uint16_t)marshal(REQ_INPUT, ctx->entity_ptr, ctx->monster_type,
                             ctx->slot, 0, current);
}

/* fires at the executor's entry */
static uint32_t tramp_action(const mhfu_bigmonster_action_ctx_t *ctx, uint32_t a1)
{
    if (action_ref == LUA_NOREF) return a1;
    return marshal(REQ_ACTIONSEL, ctx->entity_ptr, ctx->monster_type, 0, 0, a1);
}

static uint8_t tramp_slot(const mhfu_bigmonster_slot_picked_ctx_t *ctx, uint8_t current)
{
    if (slot_ref == LUA_NOREF) return current;
    return (uint8_t)marshal(REQ_SLOT, ctx->entity_ptr, ctx->monster_type,
                            ctx->original_slot, ctx->action_count, current);
}

static void tramp_overlay(const mhfu_ai_overlay_loaded_ctx_t *ctx)
{
    (void)ctx;
    if (overlay_ref == LUA_NOREF) return;
    marshal(REQ_OVERLAY, 0, 0, 0, 0, 0);
}

static void tramp_spawn(const mhfu_bigmonster_spawn_ctx_t *ctx)
{
    if (spawn_ref == LUA_NOREF || !mhfu_lua_enter()) return;   /* poll thread = direct */
    lua_State *L = mhfu_lua_vm;
    lua_rawgeti(L, LUA_REGISTRYINDEX, spawn_ref);
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->slot);
    lua_pushinteger(L, ctx->initial_hp);
    if (lua_pcall(L, 4, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] spawn err: %s", err_text(L));
        lua_pop(L, 1);
    }
    mhfu_lua_leave();
}

static void tramp_death(const mhfu_bigmonster_death_ctx_t *ctx)
{
    if (death_ref == LUA_NOREF || !mhfu_lua_enter()) return;
    lua_State *L = mhfu_lua_vm;
    lua_rawgeti(L, LUA_REGISTRYINDEX, death_ref);
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->slot);
    if (lua_pcall(L, 3, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] death err: %s", err_text(L));
        lua_pop(L, 1);
    }
    mhfu_lua_leave();
}

/* poll thread */
static void tramp_damaged(const mhfu_bigmonster_damaged_ctx_t *ctx)
{
    if (damaged_ref == LUA_NOREF || !mhfu_lua_enter()) return;
    lua_State *L = mhfu_lua_vm;
    lua_rawgeti(L, LUA_REGISTRYINDEX, damaged_ref);
    lua_pushinteger(L, (lua_Integer)ctx->entity_ptr);
    lua_pushinteger(L, ctx->monster_type);
    lua_pushinteger(L, ctx->amount);
    lua_pushinteger(L, ctx->hp);
    lua_pushinteger(L, ctx->slot);
    if (lua_pcall(L, 5, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] damaged err: %s", err_text(L));
        lua_pop(L, 1);
    }
    mhfu_lua_leave();
}

/* the quest-load thread is a game thread, so this one marshals too */
static void tramp_quest(const mhfu_quest_ctx_t *ctx)
{
    if (quest_ref == LUA_NOREF) return;
    marshal(REQ_QUEST, (uint32_t)ctx->quest, 0, 0, 0, 0);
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
