/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.em_* bindings over em_vhook, the big-monster vtable seams (src/em_vhook.cpp);
 * declared in meta/monster-ai.d.lua. */
#include "mhfu/charge.h"
#include "mhfu/em_vhook.h"
#include "mhfu/fatigue.h"
#include "mhfu/monster_events.h"
#include "mhfu/move.h"
#include "addresses.gen.h"
#include "lua_host.h"

int lb_em_installed(lua_State *L)
{
    lua_pushboolean(L, mhfu_em_installed());
    return 1;
}
int lb_em_request(lua_State *L)
{
    int ok = mhfu_em_request((uint8_t)luaL_checkinteger(L, 1),
                              (uint8_t)luaL_checkinteger(L, 2),
                              (uint8_t)luaL_optinteger(L, 3, 0));
    lua_pushboolean(L, ok);
    return 1;
}
int lb_em_substitute(lua_State *L)
{
    mhfu_em_substitute((int)luaL_checkinteger(L, 1),
                        (uint8_t)luaL_checkinteger(L, 2),
                        (uint8_t)luaL_checkinteger(L, 3),
                        (uint8_t)luaL_checkinteger(L, 4),
                        (uint8_t)luaL_checkinteger(L, 5),
                        (uint32_t)luaL_checkinteger(L, 6));
    lua_pushboolean(L, 1);
    return 1;
}
static lua_Integer table_int(lua_State *L, int stack_index, const char *name, lua_Integer fallback)
{
    lua_getfield(L, stack_index, name);
    lua_Integer value = lua_isnil(L, -1) ? fallback : luaL_checkinteger(L, -1);
    lua_pop(L, 1);
    return value;
}
static lua_Number table_number(lua_State *L, int stack_index, const char *name, lua_Number fallback)
{
    lua_getfield(L, stack_index, name);
    lua_Number value = lua_isnil(L, -1) ? fallback : luaL_checknumber(L, -1);
    lua_pop(L, 1);
    return value;
}
static int table_bool(lua_State *L, int stack_index, const char *name)
{
    lua_getfield(L, stack_index, name);
    int value = lua_toboolean(L, -1);
    lua_pop(L, 1);
    return value;
}
/* the op names in addresses.toml's order: luaL_checkoption's index + 1 is the op */
static const char *const condition_names[] = { MHFU_EM_COND_NAMES, 0 };
static const char *const effect_names[] = { MHFU_EM_EFFECT_NAMES, 0 };

/* t[key] = { "op", arg, value, ... } at most `capacity` of them, arg and value default 0 */
static void table_ops(lua_State *L, int stack_index, const char *key, const char *const *names,
                    mhfu_em_op_t *out, int capacity)
{
    lua_getfield(L, stack_index, key);
    if (!lua_isnil(L, -1)) {
        luaL_checktype(L, -1, LUA_TTABLE);
        const int count = (int)luaL_len(L, -1);
        luaL_argcheck(L, count <= capacity, 2, "too many entries in conds/effects");
        for (int position = 0; position < count; position++) {
            lua_rawgeti(L, -1, position + 1);
            luaL_checktype(L, -1, LUA_TTABLE);
            lua_rawgeti(L, -1, 1);
            out[position].op = (uint8_t)(luaL_checkoption(L, -1, NULL, names) + 1);
            lua_rawgeti(L, -2, 2);
            out[position].arg = lua_isnil(L, -1) ? 0 : (uint8_t)luaL_checkinteger(L, -1);
            lua_rawgeti(L, -3, 3);
            const lua_Integer value = lua_isnil(L, -1) ? 0 : luaL_checkinteger(L, -1);
            luaL_argcheck(L, value >= -32768 && value <= 32767, 2, "a value past a s16");
            out[position].value = (int16_t)value;
            lua_pop(L, 4);
        }
    }
    lua_pop(L, 1);
}

int lb_em_rule(lua_State *L)
{
    int slot = (int)luaL_checkinteger(L, 1);
    if (lua_isnoneornil(L, 2)) { mhfu_em_rule(slot, 0); lua_pushboolean(L, 1); return 1; }
    luaL_checktype(L, 2, LUA_TTABLE);
    mhfu_em_rule_t rule = {};
    rule.from_mask  = (uint8_t)table_int(L, 2, "from_mask", 0);
    rule.from_sub   = (uint8_t)table_int(L, 2, "from_sub", MHFU_EM_SUB_ANY);
    rule.to_main    = (uint8_t)table_int(L, 2, "to_main", 0);
    rule.to_sub     = (uint8_t)table_int(L, 2, "to_sub", 0);
    rule.mode       = (uint8_t)table_int(L, 2, "mode", 0);
    rule.flags      = (uint8_t)((table_bool(L, 2, "receding") ? MHFU_EM_RULE_RECEDING : 0)
                           | (table_bool(L, 2, "closing")  ? MHFU_EM_RULE_CLOSING  : 0)
                           | (table_bool(L, 2, "no_play")  ? MHFU_EM_RULE_NO_PLAY  : 0));
    rule.min_frames = (uint32_t)table_int(L, 2, "min_frames", 0);
    rule.dist_lo    = (float)table_number(L, 2, "dist_lo", 0.0);
    rule.dist_hi    = (float)table_number(L, 2, "dist_hi", 1.0e9);
    rule.cooldown   = (uint32_t)table_int(L, 2, "cooldown", 0);
    rule.count      = (uint32_t)table_int(L, 2, "count", (lua_Integer)MHFU_EM_UNLIMITED);
    rule.from_move  = (uint8_t)(table_int(L, 2, "from_move", -1) + 1);
    rule.play_move  = (uint8_t)(table_int(L, 2, "play_move", -1) + 1);
    lua_getfield(L, 2, "on");
    rule.on = lua_isnil(L, -1) ? 0
         : (uint8_t)(luaL_checkoption(L, -1, NULL, mhfu_monster_event_names) + MHFU_MONSTER_NOTICED);
    lua_pop(L, 1);
    rule.part       = (uint8_t)table_int(L, 2, "part", MHFU_EM_ANY_PART);
    rule.force      = (uint8_t)table_bool(L, 2, "force");
    rule.signal     = (uint8_t)(table_int(L, 2, "signal", -1) + 1);
    table_ops(L, 2, "conds", condition_names, rule.conds, MHFU_EM_CONDS);
    table_ops(L, 2, "effects", effect_names, rule.effects, MHFU_EM_EFFECTS);
    mhfu_em_rule(slot, &rule);
    lua_pushboolean(L, 1);
    return 1;
}
int lb_em_clear(lua_State *L)
{
    mhfu_em_clear();
    lua_pushboolean(L, 1);
    return 1;
}
int lb_em_status(lua_State *L)
{
    mhfu_em_status_t status;
    mhfu_em_status(&status);
    lua_newtable(L);
#define SF_INT(name, v) do { lua_pushinteger(L, (lua_Integer)(v)); lua_setfield(L, -2, name); } while (0)
    lua_pushboolean(L, (int)status.installed);   lua_setfield(L, -2, "installed");
    SF_INT("ai_ticks",   status.ai_ticks);
    SF_INT("act_enters", status.act_enters);
    SF_INT("last_main",  (status.last_pair >> 8) & 0xFF);
    SF_INT("last_sub",    status.last_pair & 0xFF);
    SF_INT("frames",     status.frames);
    lua_pushnumber(L, status.dist);              lua_setfield(L, -2, "dist");
    SF_INT("sub_hits",   status.sub_hits);
    SF_INT("sub_landed", status.sub_landed);
    SF_INT("sub_last_main", (status.sub_last_in >> 8) & 0xFF);
    SF_INT("sub_last_sub",   status.sub_last_in & 0xFF);
    SF_INT("sub_last_mode", (status.sub_last_in >> 16) & 0xFF);
    SF_INT("brain_fires", status.brain_fires);
    SF_INT("events_muted", status.events_muted);
    SF_INT("tip_pairs",  status.tip_pairs);
    SF_INT("tip_copies", status.tip_copies);
    SF_INT("look_joints", status.look_joints);
    SF_INT("look_frames", status.look_frames);
    SF_INT("cut_waits",  status.cut_waits);
    SF_INT("broken",     status.broken);
    SF_INT("sever_pct",  status.sever_pct);
    SF_INT("gate_refused", status.gate_refused);
    lua_pushboolean(L, (int)status.natural_rage); lua_setfield(L, -2, "natural_rage");
    SF_INT("req_pending", status.req_pending);
    SF_INT("req_done",    status.req_done);
    SF_INT("req_main",   (status.req_result >> 8) & 0xFF);
    SF_INT("req_sub",     status.req_result & 0xFF);
    SF_INT("own_enters",  status.own_enters);
    if (status.own_last) SF_INT("own_last", status.own_last - 1);
    lua_newtable(L);
    for (int position = 0; position < MHFU_EM_RING; position++) {
        /* oldest first: the newest entry sits at ring_idx */
        uint32_t packed = status.ring[(status.ring_idx + 1 + position) % MHFU_EM_RING];
        lua_newtable(L);
        SF_INT("main", (packed >> 8) & 0xFF);
        SF_INT("sub",   packed & 0xFF);
        SF_INT("mode", (packed >> 16) & 0xFF);
        SF_INT("subst", (packed >> 24) & 0xFF);
        lua_rawseti(L, -2, position + 1);
    }
    lua_setfield(L, -2, "ring");
    lua_newtable(L);
    for (int position = 0; position < MHFU_EM_RULES; position++) { lua_pushinteger(L, (lua_Integer)status.rule_fired[position]); lua_rawseti(L, -2, position + 1); }
    lua_setfield(L, -2, "rule_fired");
    lua_newtable(L);
    for (int position = 0; position < MHFU_EM_RULES; position++) { lua_pushinteger(L, (lua_Integer)status.rule_left[position]); lua_rawseti(L, -2, position + 1); }
    lua_setfield(L, -2, "rule_left");
    lua_newtable(L);
    for (int position = 0; position < MHFU_EM_SUBS; position++) { lua_pushinteger(L, (lua_Integer)status.sub_left[position]); lua_rawseti(L, -2, position + 1); }
    lua_setfield(L, -2, "sub_left");
    lua_newtable(L);
    for (int position = 0; position < MHFU_EM_VARS; position++) { lua_pushinteger(L, status.vars[position]); lua_rawseti(L, -2, position + 1); }
    lua_setfield(L, -2, "vars");
#undef SF_INT
    return 1;
}

/* the board: em_var(variable [, value]) reads or sets a counter; em_signal(variable) raises a signal */
int lb_em_var(lua_State *L)
{
    const int variable = (int)luaL_checkinteger(L, 1);
    if (!lua_isnoneornil(L, 2)) mhfu_em_set_var(variable, (int)luaL_checkinteger(L, 2));
    lua_pushinteger(L, mhfu_em_var(variable));
    return 1;
}

int lb_em_signal(lua_State *L)
{
    lua_pushboolean(L, mhfu_em_signal((int)luaL_checkinteger(L, 1)));
    return 1;
}

/* rage and the tail cut's gate */
int lb_em_rage(lua_State *L)
{
    lua_pushboolean(L, mhfu_em_rage(lua_toboolean(L, 1)));
    return 1;
}

int lb_em_natural_rage(lua_State *L)
{
    mhfu_em_natural_rage(lua_toboolean(L, 1));
    lua_pushboolean(L, 1);
    return 1;
}

int lb_em_sever_gate(lua_State *L)
{
    lua_pushboolean(L, mhfu_em_sever_gate((int)luaL_checkinteger(L, 1)));
    return 1;
}

/* {{joint, carrier}, ...} */
int lb_em_tip(lua_State *L)
{
    luaL_checktype(L, 1, LUA_TTABLE);
    uint8_t pairs[MHFU_EM_TIP_MAX][2];
    int count = (int)luaL_len(L, 1);
    if (count > MHFU_EM_TIP_MAX) {
        lua_pushboolean(L, 0);
        return 1;
    }
    for (int position = 0; position < count; position++) {
        lua_rawgeti(L, 1, position + 1);
        luaL_checktype(L, -1, LUA_TTABLE);
        lua_rawgeti(L, -1, 1);
        lua_rawgeti(L, -2, 2);
        pairs[position][0] = (uint8_t)luaL_checkinteger(L, -2);
        pairs[position][1] = (uint8_t)luaL_checkinteger(L, -1);
        lua_pop(L, 3);
    }
    lua_pushboolean(L, mhfu_em_tip(pairs, count));
    return 1;
}

/* { joints = { {joint, end, reach}, ... }, clips = { {input, rate}, ... } }, nil for none */
int lb_em_look(lua_State *L)
{
    if (lua_isnoneornil(L, 1)) {
        lua_pushboolean(L, mhfu_em_look(0));
        return 1;
    }
    luaL_checktype(L, 1, LUA_TTABLE);
    mhfu_em_look_t look;
    lua_getfield(L, 1, "joints");
    luaL_checktype(L, -1, LUA_TTABLE);
    lua_getfield(L, 1, "clips");
    luaL_checktype(L, -1, LUA_TTABLE);
    look.joint_count = (uint32_t)luaL_len(L, -2);
    look.clip_count = (uint32_t)luaL_len(L, -1);
    if (look.joint_count > MHFU_EM_LOOK_JOINTS || look.clip_count > MHFU_EM_LOOK_CLIPS) {
        lua_pushboolean(L, 0);
        return 1;
    }
    for (uint32_t index = 0; index < look.joint_count; index++) {
        lua_rawgeti(L, -2, (lua_Integer)index + 1);
        luaL_checktype(L, -1, LUA_TTABLE);
        for (int field = 1; field <= 3; field++) lua_rawgeti(L, -field, field);
        look.joints[index].joint = (uint8_t)luaL_checkinteger(L, -3);
        look.joints[index].end = (uint8_t)luaL_checkinteger(L, -2);
        look.joints[index].reach = (uint16_t)luaL_checkinteger(L, -1);
        lua_pop(L, 4);
    }
    for (uint32_t index = 0; index < look.clip_count; index++) {
        lua_rawgeti(L, -1, (lua_Integer)index + 1);
        luaL_checktype(L, -1, LUA_TTABLE);
        lua_rawgeti(L, -1, 1);
        lua_rawgeti(L, -2, 2);
        look.clips[index].input = (uint32_t)luaL_checkinteger(L, -2);
        look.clips[index].rate = (float)luaL_checknumber(L, -1);
        lua_pop(L, 3);
    }
    lua_pushboolean(L, mhfu_em_look(&look));
    return 1;
}

/* --- own moves (mhfu.em_move is in bind_move.cpp, beside the move spec it reads) --- */

int lb_em_moves_clear(lua_State *L)
{
    mhfu_em_moves_clear();
    lua_pushboolean(L, 1);
    return 1;
}

int lb_em_combo(lua_State *L)
{
    const mhfu_em_then_t then = {(uint8_t)luaL_checkinteger(L, 3),
                                 (uint8_t)luaL_optinteger(L, 4, MHFU_EM_NO_MOVE),
                                 (uint8_t)luaL_optinteger(L, 5, MHFU_EM_NO_MOVE),
                                 (uint8_t)luaL_optinteger(L, 6, 0)};
    lua_pushboolean(L, mhfu_em_combo((int)luaL_checkinteger(L, 1), (int)luaL_checkinteger(L, 2), &then));
    return 1;
}

int lb_em_play(lua_State *L)
{
    lua_pushboolean(L, mhfu_em_play((uint32_t)luaL_checkinteger(L, 1),
                                    (int)luaL_checkinteger(L, 2), lua_toboolean(L, 3)));
    return 1;
}

int lb_em_playing(lua_State *L)
{
    lua_pushinteger(L, mhfu_em_playing());
    return 1;
}

int lb_em_moves_status(lua_State *L)
{
    const volatile mhfu_em_moves_t *moves = mhfu_em_moves();
    lua_newtable(L);
    if (!moves) return 1;
#define SF_INT(name, v) do { lua_pushinteger(L, (lua_Integer)(v)); lua_setfield(L, -2, name); } while (0)
    SF_INT("block", (uintptr_t)moves);
    SF_INT("playing", mhfu_em_playing());
    const volatile mhfu_move_state_t *current_move = mhfu_move_state();
    int ours = current_move && moves->tag_slot != MHFU_EM_NO_MOVE && current_move->started == moves->tag_started;
    SF_INT("last", ours ? (lua_Integer)moves->tag_slot : -1);
    SF_INT("plays", moves->plays);
    SF_INT("chained", moves->chained);
    SF_INT("keys", moves->key_top);
    SF_INT("samples", moves->sample_top);
    SF_INT("turns", moves->turn_top);
    SF_INT("lunges", moves->lunge_top);
#undef SF_INT
    return 1;
}

/* --- fatigue (mhfu/fatigue.h) --- */

/* t[k] as an integer in [lo, hi], fallback when missing */
static lua_Integer table_ranged(lua_State *L, int stack_index, const char *name, lua_Integer fallback, lua_Integer low,
                          lua_Integer high)
{
    const lua_Integer value = table_int(L, stack_index, name, fallback);
    if (value < low || value > high)
        luaL_argerror(L, stack_index, lua_pushfstring(L, "%s is out of range", name));
    return value;
}

/* t.pairs = { {main, sub, cost}, ... } at the top of the stack, into config */
static int fatigue_pairs(lua_State *L, mhfu_fatigue_cfg_t *config)
{
    const int count = (int)luaL_len(L, -1);
    if (count > MHFU_FATIGUE_PAIRS) return 0;
    for (int position = 0; position < count; position++) {
        lua_rawgeti(L, -1, position + 1);
        luaL_checktype(L, -1, LUA_TTABLE);
        lua_rawgeti(L, -1, 1);
        lua_rawgeti(L, -2, 2);
        lua_rawgeti(L, -3, 3);   /* main, sub, cost at -3, -2, -1 */
        const lua_Integer main_state = luaL_checkinteger(L, -3), sub_state = luaL_checkinteger(L, -2);
        const lua_Integer cost = luaL_checkinteger(L, -1);
        luaL_argcheck(L, main_state >= 0 && main_state <= 255 && sub_state >= 0 && sub_state <= 255, 1, "a pair past a byte");
        luaL_argcheck(L, cost >= -32768 && cost <= 32767, 1, "a cost past a s16");
        config->pairs[position].main = (uint8_t)main_state;
        config->pairs[position].sub = (uint8_t)sub_state;
        config->pairs[position].cost = (int16_t)cost;
        lua_pop(L, 4);
    }
    config->pair_count = (uint16_t)count;
    return 1;
}

/* t.own = { [slot] = cost }, a table at the top of the stack, into config */
static void fatigue_own(lua_State *L, mhfu_fatigue_cfg_t *config)
{
    lua_pushnil(L);
    while (lua_next(L, -2)) {
        luaL_argcheck(L, lua_isinteger(L, -2), 1, "own is keyed by slot");
        const lua_Integer slot = lua_tointeger(L, -2), cost = luaL_checkinteger(L, -1);
        luaL_argcheck(L, slot >= 0 && slot < MHFU_FATIGUE_OWN, 1, "an own slot past the registry");
        luaL_argcheck(L, cost >= -32768 && cost <= 32767, 1, "a cost past a s16");
        config->own[slot] = (int16_t)cost;
        lua_pop(L, 1);
    }
}

int lb_em_fatigue(lua_State *L)
{
    if (lua_isnoneornil(L, 1)) {
        lua_pushboolean(L, mhfu_em_fatigue(0));
        return 1;
    }
    luaL_checktype(L, 1, LUA_TTABLE);
    mhfu_fatigue_cfg_t config = {};
    config.max = (int32_t)table_ranged(L, 1, "max", 1000, 1, MHFU_FATIGUE_MAX);
    config.refill = (int32_t)table_ranged(L, 1, "refill", config.max / 2 > 0 ? config.max / 2 : 1, 1, config.max);
    config.tired_frames = (uint32_t)table_ranged(L, 1, "tired", 2250, 1, 0x7FFFFFFF);
    config.low_hp_pct = (uint8_t)table_ranged(L, 1, "low_hp", 0, 0, 100);
    config.calm = (uint8_t)table_bool(L, 1, "calm");
    config.starts[0] = config.starts[1] = config.max;
    if (lua_getfield(L, 1, "starts") == LUA_TTABLE) {
        lua_rawgeti(L, -1, 1);
        config.starts[0] = config.starts[1] = lua_isnil(L, -1) ? config.max : (int32_t)luaL_checkinteger(L, -1);
        lua_pop(L, 1);
        lua_rawgeti(L, -1, 2);
        if (!lua_isnil(L, -1)) config.starts[1] = (int32_t)luaL_checkinteger(L, -1);
        lua_pop(L, 1);
    }
    lua_pop(L, 1);
    int fits = 1;
    if (lua_getfield(L, 1, "pairs") == LUA_TTABLE) fits = fatigue_pairs(L, &config);
    lua_pop(L, 1);
    if (lua_getfield(L, 1, "own") == LUA_TTABLE) fatigue_own(L, &config);
    lua_pop(L, 1);
    lua_pushboolean(L, fits && mhfu_em_fatigue(&config));
    return 1;
}

int lb_em_fatigue_status(lua_State *L)
{
    mhfu_fatigue_status_t status;
    mhfu_em_fatigue_status(&status);
    lua_newtable(L);
#define SF_INT(name, v) do { lua_pushinteger(L, (lua_Integer)(v)); lua_setfield(L, -2, name); } while (0)
    lua_pushboolean(L, (int)status.armed);  lua_setfield(L, -2, "armed");
    lua_pushboolean(L, (int)status.tired);  lua_setfield(L, -2, "tired");
    SF_INT("stamina", status.stamina);
    SF_INT("left",    status.left);
    SF_INT("charges", status.charges);
    SF_INT("spells",  status.spells);
    SF_INT("gauge",   status.gauge);
#undef SF_INT
    return 1;
}

/* --- charge (mhfu/charge.h) --- */

/* t.ups = { [slot] = { g95, g75, g40, glow } }, a table place the top of the stack, into config: the ups
 * by slot, so the same table is always the same settings. 0 when there are too many. */
static int charge_ups(lua_State *L, mhfu_charge_cfg_t *config)
{
    int count = 0;
    lua_pushnil(L);
    while (lua_next(L, -2)) {
        luaL_argcheck(L, lua_isinteger(L, -2), 1, "ups is keyed by slot");
        luaL_argcheck(L, lua_istable(L, -1), 1, "an up is { g95, g75, g40, glow }");
        if (count >= MHFU_CHARGE_MAX_UPS) {
            lua_pop(L, 2);
            return 0;
        }
        const lua_Integer slot = lua_tointeger(L, -2);
        luaL_argcheck(L, slot >= 0 && slot < MHFU_EM_MOVES, 1, "an up slot past the registry");
        mhfu_charge_up_t charge_up = {};
        charge_up.slot = (uint8_t)slot;
        for (int gain_index = 0; gain_index < 4; gain_index++) {
            lua_rawgeti(L, -1, gain_index + 1);
            const lua_Integer value = lua_isnil(L, -1) ? 0 : luaL_checkinteger(L, -1);
            luaL_argcheck(L, value >= -32768 && value <= 32767, 1, "a gain past a s16");
            charge_up.gain[gain_index] = (int16_t)value;
            lua_pop(L, 1);
        }
        int place = count++;
        for (; place > 0 && config->ups[place - 1].slot > charge_up.slot; place--) config->ups[place] = config->ups[place - 1];
        config->ups[place] = charge_up;
        lua_pop(L, 1);
    }
    config->up_count = (uint8_t)count;
    return 1;
}

/* t.discharge = { {main, sub}, ... } at the top of the stack, into config */
static int charge_pairs(lua_State *L, mhfu_charge_cfg_t *config)
{
    const int count = (int)luaL_len(L, -1);
    if (count > MHFU_CHARGE_MAX_PAIRS) return 0;
    for (int position = 0; position < count; position++) {
        lua_rawgeti(L, -1, position + 1);
        luaL_checktype(L, -1, LUA_TTABLE);
        lua_rawgeti(L, -1, 1);
        lua_rawgeti(L, -2, 2);   /* main, sub at -2, -1 */
        const lua_Integer main_state = luaL_checkinteger(L, -2), sub_state = luaL_checkinteger(L, -1);
        luaL_argcheck(L, main_state >= 0 && main_state <= 255 && sub_state >= 0 && sub_state <= 255, 1, "a pair past a byte");
        config->pairs[position].main = (uint8_t)main_state;
        config->pairs[position].sub = (uint8_t)sub_state;
        lua_pop(L, 3);
    }
    config->pair_count = (uint8_t)count;
    return 1;
}

int lb_em_charge(lua_State *L)
{
    if (lua_isnoneornil(L, 1)) {
        lua_pushboolean(L, mhfu_em_charge(0));
        return 1;
    }
    luaL_checktype(L, 1, LUA_TTABLE);
    mhfu_charge_cfg_t config = {};
    config.transform = (uint8_t)table_ranged(L, 1, "transform", MHFU_CHARGE_NO_SLOT, 0, 255);
    config.grid = (uint8_t)table_ranged(L, 1, "grid", 0, 0, 255);
    config.chip_gauge = (int16_t)table_ranged(L, 1, "chip_gauge", 0, -32768, 32767);
    config.chip_durability = (int16_t)table_ranged(L, 1, "chip_durability", 0, -32768, 32767);
    config.cooldown_up = (uint16_t)table_ranged(L, 1, "cooldown_up", 420, 0, 65535);
    config.cooldown_out = (uint16_t)table_ranged(L, 1, "cooldown_out", 900, 0, 65535);
    int fits = 1;
    if (lua_getfield(L, 1, "ups") == LUA_TTABLE) fits = charge_ups(L, &config);
    lua_pop(L, 1);
    if (fits && lua_getfield(L, 1, "discharge") == LUA_TTABLE) fits = charge_pairs(L, &config);
    lua_pop(L, 1);
    lua_pushboolean(L, fits && mhfu_em_charge(&config));
    return 1;
}

int lb_em_charge_status(lua_State *L)
{
    mhfu_charge_status_t status;
    mhfu_em_charge_status(&status);
    lua_newtable(L);
#define SF_INT(name, v) do { lua_pushinteger(L, (lua_Integer)(v)); lua_setfield(L, -2, name); } while (0)
    lua_pushboolean(L, (int)status.armed);    lua_setfield(L, -2, "armed");
    lua_pushboolean(L, (int)status.charged);  lua_setfield(L, -2, "charged");
    SF_INT("gauge",      status.gauge);
    SF_INT("durability", status.durability);
    SF_INT("cooldown",   status.cooldown);
    SF_INT("ups",        status.up_starts);
    SF_INT("transforms", status.transforms);
    SF_INT("discharges", status.discharges);
    SF_INT("hits",       status.hits);
    SF_INT("asked",      status.asked);
#undef SF_INT
    return 1;
}
