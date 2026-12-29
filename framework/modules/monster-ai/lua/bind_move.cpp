/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.move_* bindings over the move player (src/move.cpp), and mhfu.em_move, the own move
 * registry's, which takes the same spec; declared in meta/monster-ai.d.lua. */
#include "mhfu/em_vhook.h"
#include "mhfu/memory.h"
#include "mhfu/move.h"
#include "mhfu/projectile.h"
#include "mhfu/steer.h"
#include "addresses.gen.h"
#include "lua_host.h"

static int opt_field(lua_State *L, int table, const char *key, int fallback)
{
    lua_getfield(L, table, key);
    int value = lua_isnil(L, -1) ? fallback : (int)luaL_checkinteger(L, -1);
    lua_pop(L, 1);
    return value;
}

/* table[position] of an integer list, fallback where missing */
static int list_at(lua_State *L, int table, int position, int fallback)
{
    lua_rawgeti(L, table, position);
    int value = lua_isnil(L, -1) ? fallback : (int)luaL_checkinteger(L, -1);
    lua_pop(L, 1);
    return value;
}

/* the nearest unit */
static int in_turn(int degrees, int turn) { return (degrees * turn + (degrees < 0 ? -180 : 180)) / 360; }

/* table[key]: attacks { frame, id, end }, projectiles { frame, kind, bone, variant, pitch, yaw }
 * (degrees, pitch down) or flames { frame, kind, bone }, in the move's one list */
static void launches(lua_State *L, int table, const char *key, mhfu_move_t *move)
{
    if (lua_getfield(L, table, key) == LUA_TTABLE) {
        const int list = lua_gettop(L), count = (int)luaL_len(L, list);
        for (int position = 1; position <= count && move->attack_count < MHFU_MOVE_MAX_ATTACKS; position++) {
            if (lua_rawgeti(L, list, position) == LUA_TTABLE) {
                const int one = lua_gettop(L);
                mhfu_move_attack_t *attack = &move->attacks[move->attack_count++];
                attack->frame = (uint16_t)list_at(L, one, 1, 0);
                attack->id = (uint16_t)list_at(L, one, 2, 0);
                if (*key == 'a') {
                    attack->end = (uint16_t)list_at(L, one, 3, 0);
                } else {
                    const int bone = list_at(L, one, 3, 0);
                    luaL_argcheck(L, bone > 0 && bone <= 0xFF && attack->id <= 0xFF, table,
                                  "a projectile and a flame have a kind 0..255 and a bone 1..255");
                    attack->bone = (uint8_t)bone;
                    const int variant = *key == 'f' ? MHFU_MOVE_FLAME : list_at(L, one, 4, 0);
                    attack->id |= (uint16_t)(variant << 8);
                    attack->end = (uint16_t)in_turn(list_at(L, one, 5, 0), 0x10000);
                    attack->yaw = (int8_t)in_turn(list_at(L, one, 6, 0), 0x100);
                }
            }
            lua_pop(L, 1);
        }
    }
    lua_pop(L, 1);
}

static int hex(int character)
{
    return character >= '0' && character <= '9' ? character - '0' : character >= 'a' && character <= 'f' ? character - 'a' + 10 : -1;
}

/* the 16 bits in the 4 hex digits at c */
static int hex16(lua_State *L, const char *digits)
{
    int bits = 0;
    for (int position = 0; position < 4; position++) {
        int digit = hex(digits[position]);
        luaL_argcheck(L, digit >= 0, 2, "lead, steer.curve, steer.travel and steer.code_turn are hex digits");
        bits = bits * 16 + digit;
    }
    return bits;
}

/* the sample in the 8 hex digits at c */
static mhfu_travel_sample_t sample_at(lua_State *L, const char *digits)
{
    mhfu_travel_sample_t sample;
    sample.x = (int16_t)hex16(L, digits);
    sample.z = (int16_t)hex16(L, digits + 4);
    return sample;
}

/* the move spec (meta/monster-ai.d.lua mhfu.Move), the one parser of it */
static void spec_of(lua_State *L, int table, mhfu_move_t *move)
{
    mhfu_move_init_spec(move, (uint16_t)opt_field(L, table, "entry", 0));
    move->length = (uint16_t)opt_field(L, table, "length", 0);
    int start = opt_field(L, table, "start", 0), stop = opt_field(L, table, "stop", 0);
    luaL_argcheck(L, start >= 0 && start <= 0xFFFF && stop >= 0 && stop <= 0xFFFF, table,
                  "start and stop are clip frames, 0..65535");
    move->start = (uint16_t)start;
    move->stop = (uint16_t)stop;
    const int none = MHFU_BLEND_MOST + 1, blend = opt_field(L, table, "blend", none);
    luaL_argcheck(L, blend >= -MHFU_BLEND_MOST && blend <= none, table, "blend is AI frames, -63..63");
    move->blend = blend == none ? 0 : MHFU_BLEND_FRAMES(blend);
    size_t digits = 0;
    lua_getfield(L, table, "lead");
    if (const char *lead = lua_tolstring(L, -1, &digits)) {
        luaL_argcheck(L, digits == 8 && move->blend, table, "lead is 8 hex digits and needs a blend");
        move->lead = sample_at(L, lead);
        move->leads = 1;
    }
    lua_pop(L, 1);
    if (lua_getfield(L, table, "near") == LUA_TTABLE) {
        const int near = lua_gettop(L), distance = opt_field(L, near, "distance", 0);
        const int pass = opt_field(L, near, "lets_pass", 0);
        if (lua_getfield(L, near, "frames") == LUA_TTABLE)
            for (int index = 0; index < MHFU_MOVE_MAX_NEAR; index++)
                move->near_frames[index] = (uint16_t)list_at(L, near + 1, index + 1, 0);
        lua_pop(L, 1);
        move->near = (uint16_t)distance;
        move->near_how = (uint8_t)(pass << MHFU_MOVE_NEAR_PASS);
        static const struct { const char *name; uint8_t bit; } HOW[] = {
            {"ends", MHFU_MOVE_NEAR_OVER}, {"once", MHFU_MOVE_NEAR_ONCE}, {"past", MHFU_MOVE_NEAR_PAST},
            {"covers", MHFU_MOVE_NEAR_COVERS}, {"keeps", 1 << MHFU_MOVE_NEAR_PASS}};
        for (const auto &how : HOW) {
            lua_getfield(L, near, how.name);
            if (lua_toboolean(L, -1)) move->near_how |= how.bit;
            lua_pop(L, 1);
        }
        const int covers = move->near_how & MHFU_MOVE_NEAR_COVERS;
        luaL_argcheck(L, distance > (covers ? -0x8001 : 0) && distance <= (covers ? 0x7FFF : 0xFFFF)
                      && pass >= 0 && pass <= 0xF,
                      table, "near is frames, distance, lets_pass 0..15");
    }
    lua_pop(L, 1);
    move->part = (uint8_t)opt_field(L, table, "part", 0);
    move->spawner = (uint32_t)opt_field(L, table, "spawner", 0);
    lua_getfield(L, table, "skip");
    move->skip = (uint8_t)lua_toboolean(L, -1);
    lua_pop(L, 1);
    lua_getfield(L, table, "host_attacks");
    move->host_attacks = (uint8_t)lua_toboolean(L, -1);
    lua_pop(L, 1);
    if (lua_getfield(L, table, "carrier") == LUA_TTABLE) {
        int carrier = lua_gettop(L);
        move->carrier_main = (uint8_t)list_at(L, carrier, 1, MHFU_MOVE_HUB_MAIN);
        move->carrier_sub = (uint8_t)list_at(L, carrier, 2, MHFU_MOVE_HUB_SUB);
    }
    lua_pop(L, 1);
    if (lua_getfield(L, table, "back") == LUA_TTABLE) {
        int back = lua_gettop(L);
        move->back_main = (uint8_t)list_at(L, back, 1, 0);
        move->back_sub = (uint8_t)list_at(L, back, 2, 0);
        move->back_mode = (uint8_t)list_at(L, back, 3, 0);
    }
    lua_pop(L, 1);
    launches(L, table, "attacks", move);
    launches(L, table, "projectiles", move);
    launches(L, table, "flames", move);
}

static const char *const TURNS[] = {"still", "hunter", "away", "fixed", "aim", NULL};
static const char *const HOLDS[] = {"turns", "stands", "only", NULL};
static const char *const ALONGS[] = {"start", "facing", "target", "target_z", "faced", NULL};
static const char *const SIGHTS[] = {"start", "kept", "now", "ahead", NULL};

/* A turn of t.steer or of its `extras`: turn = "still" | "hunter" | "away" | "fixed" | "aim", rate
 * (YAW units a frame), window = { from, to } (clip frames the hunter and away turns apply in, a
 * fixed turn and an aim spread across), hold = "turns" | "stands" | "only", total (degrees; an
 * aim's most, 180 by default) over frames */
static void turn_of(lua_State *L, int table, mhfu_steer_t *steer)
{
    lua_getfield(L, table, "turn");
    if (!lua_isnil(L, -1)) steer->turn = (uint8_t)luaL_checkoption(L, -1, NULL, TURNS);
    lua_pop(L, 1);
    lua_getfield(L, table, "hold");
    if (!lua_isnil(L, -1)) steer->hold = (uint8_t)luaL_checkoption(L, -1, NULL, HOLDS);
    lua_pop(L, 1);
    steer->rate = (uint16_t)opt_field(L, table, "rate", 64);
    steer->frames = (uint16_t)opt_field(L, table, "frames", 1);
    lua_getfield(L, table, "total");
    const lua_Number most = steer->turn == MHFU_STEER_AIM ? 180 : 0;
    steer->total = (int32_t)(luaL_optnumber(L, -1, most) * MHFU_STEER_TURN / 360);
    lua_pop(L, 1);
    if (lua_getfield(L, table, "window") == LUA_TTABLE) {
        int window_index = lua_gettop(L);
        int from_frame = list_at(L, window_index, 1, 0), to_frame = list_at(L, window_index, 2, 0);
        luaL_argcheck(L, from_frame >= 0 && from_frame < to_frame && to_frame <= 0xFFFF, 2,
                      "steer.window is { from, to } with 0 <= from < to");
        steer->win_from = (uint16_t)from_frame;
        steer->win_to = (uint16_t)to_frame;
    }
    lua_pop(L, 1);
}

/* the turns after t.steer's own: steer.extras = { { turn = ..., ... }, ... } */
static void extras_of(lua_State *L, int steer_index, mhfu_steer_spec_t *spec)
{
    if (lua_getfield(L, steer_index, "extras") == LUA_TTABLE) {
        int list = lua_gettop(L);
        int count = (int)luaL_len(L, list);
        luaL_argcheck(L, count <= MHFU_STEER_EXTRAS, 2, "steer.extras is up to STEER_EXTRAS turns");
        for (int position = 1; position <= count; position++) {
            luaL_argcheck(L, lua_rawgeti(L, list, position) == LUA_TTABLE, 2,
                          "steer.extras is a list of turns");
            turn_of(L, lua_gettop(L), &spec->extras[spec->extra_count++]);
            lua_pop(L, 1);
        }
    }
    lua_pop(L, 1);
}

/* the clip's speeds: steer.speeds = { { frame, percent }, ... }, by frame */
static void speeds_of(lua_State *L, int steer_index, mhfu_steer_spec_t *spec)
{
    if (lua_getfield(L, steer_index, "speeds") == LUA_TTABLE) {
        int list = lua_gettop(L);
        int count = (int)luaL_len(L, list);
        luaL_argcheck(L, count <= MHFU_STEER_SPEEDS, 2, "steer.speeds is up to STEER_SPEEDS keys");
        for (int position = 1; position <= count; position++) {
            luaL_argcheck(L, lua_rawgeti(L, list, position) == LUA_TTABLE, 2,
                          "steer.speeds is a list of { frame, percent }");
            int key = lua_gettop(L);
            int frame = list_at(L, key, 1, -1), percent = list_at(L, key, 2, 0);
            luaL_argcheck(L, frame >= 0 && frame <= 0xFFFF && percent > 0 && percent <= 0xFFFF, 2,
                          "steer.speeds is a list of { frame, percent }, percent above 0");
            spec->speeds[spec->speed_count].frame = (uint16_t)frame;
            spec->speeds[spec->speed_count++].percent = (uint16_t)percent;
            lua_pop(L, 1);
        }
    }
    lua_pop(L, 1);
}

static void slides_of(lua_State *L, int steer_index, mhfu_steer_spec_t *spec)
{
    if (lua_getfield(L, steer_index, "slides") == LUA_TTABLE) {
        const int list = lua_gettop(L), count = (int)luaL_len(L, list);
        luaL_argcheck(L, count <= MHFU_STEER_SLIDES, 2, "steer.slides is up to STEER_SLIDES");
        for (int position = 0; position < count; position++) {
            luaL_argcheck(L, lua_rawgeti(L, list, position + 1) == LUA_TTABLE, 2,
                          "steer.slides is a list of { from, x, z }");
            const int slide = lua_gettop(L);
            spec->slides[position].from = (uint16_t)list_at(L, slide, 1, 0);
            spec->slides[position].step.x = (int16_t)list_at(L, slide, 2, 0);
            spec->slides[position].step.z = (int16_t)list_at(L, slide, 3, 0);
            lua_pop(L, 1);
        }
    }
    lua_pop(L, 1);
}

/* t.steer (mhfu/steer.h): a turn (turn_of), extras = more of them, dir (degrees), walls,
 * stuck = { main, sub, mode }, speeds = { { frame, percent }, ... }, along = "start" | "facing" |
 * "target" | "target_z" | "faced" (the frame its travel is in), settles (the least n of a hand-over whose angle it turns out while it blends in),
 * slides = { { from, x, z }, ... } (mhfu_steer_slide_t, what it slides by then),
 * curve = the entry's string in the port's turns module, travel = the move's own travel as the
 * port's moves module writes it (8 hex digits a sample: x then z, 16 bits each, in
 * 1/STEER_TRAVEL_SCALE units), code_turn = the move's code turn (4 hex digits a value, a signed
 * 16 bits of YAW units, cumulative; turn = "aim" without a window scales it to the angle to the
 * target),
 * lunge = { window = { lo, hi }, near, span, base, range, sight, at } */
static void steer_of(lua_State *L, int table, mhfu_steer_spec_t *spec)
{
    mhfu_steer_init_spec(spec);
    if (lua_getfield(L, table, "steer") != LUA_TTABLE) {
        lua_pop(L, 1);
        return;
    }
    int steer_index = lua_gettop(L);
    turn_of(L, steer_index, &spec->steer);
    extras_of(L, steer_index, spec);
    speeds_of(L, steer_index, spec);
    slides_of(L, steer_index, spec);
    lua_getfield(L, steer_index, "walls");
    spec->steer.walls = (uint8_t)lua_toboolean(L, -1);
    lua_pop(L, 1);
    lua_getfield(L, steer_index, "along");
    if (!lua_isnil(L, -1)) spec->along = (uint8_t)luaL_checkoption(L, -1, NULL, ALONGS);
    lua_pop(L, 1);
    lua_getfield(L, steer_index, "settles");
    spec->settles = (uint8_t)luaL_optinteger(L, -1, 0);
    lua_pop(L, 1);
    lua_getfield(L, steer_index, "dir");
    spec->steer.dir = (uint16_t)(int32_t)(luaL_optnumber(L, -1, 0) * MHFU_STEER_TURN / 360);
    lua_pop(L, 1);
    if (lua_getfield(L, steer_index, "stuck") == LUA_TTABLE) {
        int stuck_index = lua_gettop(L);
        spec->stuck_main = (uint8_t)list_at(L, stuck_index, 1, spec->stuck_main);
        spec->stuck_sub = (uint8_t)list_at(L, stuck_index, 2, spec->stuck_sub);
        spec->stuck_mode = (uint8_t)list_at(L, stuck_index, 3, spec->stuck_mode);
    }
    lua_pop(L, 1);
    size_t length = 0;
    lua_getfield(L, steer_index, "curve");
    const char *text = lua_isstring(L, -1) ? lua_tolstring(L, -1, &length) : NULL;
    for (size_t position = 0; text && position + 4 <= length && spec->key_count < MHFU_STEER_KEYS; position += 4)
        spec->keys[spec->key_count++] = (uint16_t)hex16(L, text + position);
    lua_pop(L, 1);
    lua_getfield(L, steer_index, "travel");
    text = lua_isstring(L, -1) ? lua_tolstring(L, -1, &length) : NULL;
    luaL_argcheck(L, !text || (length % 8 == 0 && length / 8 <= MHFU_STEER_SAMPLES), 2,
                  "steer.travel is up to STEER_SAMPLES samples of 8 hex digits");
    for (size_t position = 0; text && position < length; position += 8)
        spec->samples[spec->sample_count++] = sample_at(L, text + position);
    lua_pop(L, 1);
    lua_getfield(L, steer_index, "code_turn");
    text = lua_isstring(L, -1) ? lua_tolstring(L, -1, &length) : NULL;
    luaL_argcheck(L, !text || (length % 4 == 0 && length / 4 <= MHFU_STEER_TURNS), 2,
                  "steer.code_turn is up to STEER_TURNS values of 4 hex digits");
    for (size_t position = 0; text && position < length; position += 4) spec->turns[spec->turn_count++] = (int16_t)hex16(L, text + position);
    lua_pop(L, 1);
    luaL_argcheck(L, spec->steer.turn != MHFU_STEER_AIM || spec->turn_count || spec->steer.win_to, 2,
                  "steer.turn = \"aim\" needs steer.code_turn or steer.window");
    if (lua_getfield(L, steer_index, "lunge") == LUA_TTABLE) {
        int lunge_index = lua_gettop(L);
        luaL_argcheck(L, lua_getfield(L, lunge_index, "window") == LUA_TTABLE, 2,
                      "steer.lunge needs a window = { lo, hi }");
        int window_index = lua_gettop(L);
        int low = list_at(L, window_index, 1, 0), high = list_at(L, window_index, 2, 0);
        luaL_argcheck(L, low >= 0 && low < high && high <= 0xFFFF, 2,
                      "steer.lunge.window is { lo, hi } with 0 <= lo < hi");
        spec->lunge.lo = (uint16_t)low;
        spec->lunge.hi = (uint16_t)high;
        lua_pop(L, 1);
        lua_getfield(L, lunge_index, "near");
        spec->lunge.near = (float)luaL_optnumber(L, -1, 0);
        lua_getfield(L, lunge_index, "span");
        spec->lunge.span = (float)luaL_optnumber(L, -1, 0);
        lua_getfield(L, lunge_index, "base");
        spec->lunge.base = (float)luaL_optnumber(L, -1, 0);
        lua_getfield(L, lunge_index, "range");
        spec->lunge.range = (float)luaL_optnumber(L, -1, 0);
        lua_getfield(L, lunge_index, "sight");
        spec->lunge.sight = (uint16_t)luaL_checkoption(L, -1, SIGHTS[0], SIGHTS);
        lua_pop(L, 5);
        spec->lunge.at = (uint16_t)opt_field(L, lunge_index, "at", 0);
    }
    lua_pop(L, 2);
}

int lb_move_play(lua_State *L)
{
    uint32_t entity = (uint32_t)luaL_checkinteger(L, 1);
    mhfu_move_t move;
    if (lua_istable(L, 2)) {
        spec_of(L, 2, &move);
        move.force = (uint8_t)lua_toboolean(L, 3);
        mhfu_steer_spec_t spec;
        steer_of(L, 2, &spec);
        mhfu_move_steer(&spec);
    } else {
        /* a MOVE struct the debugger wrote, word by word, FORCE included; it wrote
         * STEER_STATE.NEXT itself */
        uint32_t address = (uint32_t)luaL_checkinteger(L, 2);
        luaL_argcheck(L, (address & 3) == 0, 2, "a MOVE struct is word aligned");
        uint32_t *words = (uint32_t *)&move;
        for (unsigned position = 0; position < sizeof(move) / 4; position++) words[position] = mhfu_mem_read_u32(address + 4 * position);
    }
    lua_pushboolean(L, mhfu_move_play(entity, &move));
    return 1;
}

/* an own move: the spec, `after`, `after_right` and `after_ahead`, the slots played when it ends, and
 * `hand`, how the one played blends in (mhfu.OwnMove) */
int lb_em_move(lua_State *L)
{
    int slot = (int)luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TTABLE);
    mhfu_move_t move;
    spec_of(L, 2, &move);
    mhfu_steer_spec_t spec;
    steer_of(L, 2, &spec);
    mhfu_em_next_t next = {};
    next.after = {(uint8_t)opt_field(L, 2, "after", MHFU_EM_NO_MOVE),
                  (uint8_t)opt_field(L, 2, "after_right", MHFU_EM_NO_MOVE),
                  (uint8_t)opt_field(L, 2, "after_ahead", MHFU_EM_NO_MOVE),
                  (uint8_t)opt_field(L, 2, "ahead", 0)};
    size_t length = 0;
    lua_getfield(L, 2, "hand");
    const char *hand = lua_isstring(L, -1) ? lua_tolstring(L, -1, &length) : NULL;
    luaL_argcheck(L, !hand || length == 2 * sizeof(next.hand), 2, "hand is 16 hex digits");
    for (size_t position = 0; position < length; position++) {
        const int digit = hex(hand[position]);
        luaL_argcheck(L, digit >= 0, 2, "hand is 16 hex digits");
        next.hand[position / 2] |= (uint8_t)(digit << (4 * (position & 1)));
    }
    lua_pop(L, 1);
    lua_pushboolean(L, mhfu_em_move(slot, &move, &spec, &next));
    return 1;
}

static const char *const REACTS[] = {"flinch", NULL};

int lb_move_react(lua_State *L)
{
    int kind = luaL_checkoption(L, 1, NULL, REACTS);
    uint32_t entity = (uint32_t)luaL_checkinteger(L, 2);
    if (lua_isnoneornil(L, 3)) {
        lua_pushboolean(L, mhfu_move_react(kind, entity, NULL, NULL));
        return 1;
    }
    luaL_checktype(L, 3, LUA_TTABLE);
    mhfu_move_t move;
    spec_of(L, 3, &move);
    mhfu_steer_spec_t spec;
    steer_of(L, 3, &spec);
    lua_pushboolean(L, mhfu_move_react(kind, entity, &move, &spec));
    return 1;
}

int lb_move_stop(lua_State *L)
{
    mhfu_move_stop();
    lua_pushboolean(L, 1);
    return 1;
}

int lb_move_block(lua_State *L)
{
    lua_pushinteger(L, (lua_Integer)(uintptr_t)mhfu_move_state());
    return 1;
}

static void push_floats(lua_State *L, const volatile float *values, int count, const char *name)
{
    lua_createtable(L, count, 0);
    for (int position = 0; position < count; position++) { lua_pushnumber(L, values[position]); lua_rawseti(L, -2, position + 1); }
    lua_setfield(L, -2, name);
}

int lb_move_status(lua_State *L)
{
    const volatile mhfu_move_state_t *state = mhfu_move_state();
    lua_newtable(L);
    if (!state) return 1;
#define SF_INT(name, v) do { lua_pushinteger(L, (lua_Integer)(v)); lua_setfield(L, -2, name); } while (0)
    SF_INT("started", state->started);
    SF_INT("pending", state->pending);
    SF_INT("state", state->state);
    SF_INT("end_reason", state->end);
    SF_INT("entity", state->entity);
    SF_INT("entry", state->move.entry);
    SF_INT("frames", state->frames);
    SF_INT("skipped", state->skipped);
    SF_INT("end_main", state->end_pair >> 8);
    SF_INT("end_sub", state->end_pair & 0xFF);
    SF_INT("end_frame", state->end_frame);
    SF_INT("waited", state->waited);
    SF_INT("reactions", state->reactions);
    SF_INT("react_entity", state->react_entity);
    SF_INT("react_parts", state->react_parts);
    SF_INT("react_part", state->react_part);
    SF_INT("react_main", (state->react_pair >> 8) & 0xFF);
    SF_INT("react_sub", state->react_pair & 0xFF);
    push_floats(L, state->peak, 3, "peak");
    push_floats(L, state->clip_end, 3, "clip_end");
    lua_createtable(L, state->move.attack_count, 0);
    for (int position = 0; position < state->move.attack_count && position < MHFU_MOVE_MAX_ATTACKS; position++) {
        lua_createtable(L, 0, 5);
        SF_INT("frame", state->spawn_frame[position] == 0xFFFFFFFFu ? -1 : (lua_Integer)state->spawn_frame[position]);
        lua_pushnumber(L, state->spawn_cursor[position]);
        lua_setfield(L, -2, "cursor");
        SF_INT("node", state->spawn_node[position]);
        SF_INT("ended", state->ended_frame[position] == 0xFFFFFFFFu ? -1 : (lua_Integer)state->ended_frame[position]);
        SF_INT("ended_state", state->ended_state[position]);
        lua_rawseti(L, -2, position + 1);
    }
    lua_setfield(L, -2, "spawns");
#undef SF_INT
    return 1;
}

int lb_projectile_own(lua_State *L)
{
    const uintptr_t own = (uint32_t)luaL_checkinteger(L, 1);
    mhfu_projectile_own((const mhfu_own_projectile_t *)own, (uint32_t)luaL_checkinteger(L, 2));
    return 0;
}
