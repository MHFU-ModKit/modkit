/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Combat for clones and scripted movesets: the engine's attack resolver, its
 * effect spawn, the per-frame clone driver and the clone combat-node swap; declared in
 * lua/meta/mhfu.d.lua. */
#include "mhfu/ai.h"
#include "mhfu/call.h"
#include "mhfu/entity.h"
#include "mhfu/hooks.h"
#include "mhfu/ids.h"
#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "mhfu/types.h"
#include "addresses.gen.h"
#include "hooks.gen.h"
#include "wrap.h"
#include "lua_host.h"

int lb_resolve_attack(lua_State *L)
{
    uint32_t entity = (uint32_t)luaL_checkinteger(L, 1);
    if (entity >= MHFU_MAIN_RAM && entity < MHFU_EXTRA_RAM_END) mhfu_call(MHFU_ATTACK_RESOLVER, entity);
    return 0;
}

/* Species code emits effects as literal arguments, so a ported monster only gets its own
 * by a script calling this at the right frame. This is em75's spawn_effect wrapper
 * (MHFU_EM75_SPAWN_EFFECT) rebuilt on addresses resident for every species:
 *
 *     joints = *(u32*)(entity + ENTITY.JOINTS)
 *     pos    = joints + bone * JOINT_SIZE + JOINT.POSITION   ; that bone's world xyz
 *     owner  = EFFECT_OWNER(entity)
 *     base   = BASE_SPECIES[entity species]                  ; s8
 *     EFFECT_SPAWN(entity, id, base, owner, bone, &pos, 3)
 *
 * MHFU_IN_SECTION drops the spawn outside the player's section. It allocates from the
 * effect manager; whether any game-thread context, not only an override callback, is
 * enough is open. A per-frame driver on the ai_step prefix is withheld until shown safe;
 * the frame-accurate spawn a moveset wants (MHFU_EFFECT_SPAWN_FRAMED) is reached by
 * wrapping an em-overlay vtable slot, not an AI-tick prefix. */

static const float *mhfu_bone_world(uint32_t entity, int bone)
{
    if (entity < MHFU_MAIN_RAM || entity >= MHFU_EXTRA_RAM_END) return 0;
    if (bone < 0 || bone > 255) return 0;
    uint32_t joints = mhfu_mem_read_u32(entity + MHFU_ENTITY_JOINTS);
    if (joints < MHFU_MAIN_RAM || joints >= MHFU_EXTRA_RAM_END) return 0;
    return (const float *)(joints + (uint32_t)bone * MHFU_JOINT_SIZE + MHFU_JOINT_POSITION);
}

int lb_bone_pos(lua_State *L)
{
    const float *position = mhfu_bone_world((uint32_t)luaL_checkinteger(L, 1),
                                     (int)luaL_checkinteger(L, 2));
    if (!position) return 0;
    lua_pushnumber(L, position[0]); lua_pushnumber(L, position[1]); lua_pushnumber(L, position[2]);
    return 3;
}

static int mhfu_fx_spawn(uint32_t entity, int eid, int bone)
{
    const float *position = mhfu_bone_world(entity, bone);
    if (!position) return 0;
    /* the engine takes the vec3 by pointer to a stack copy, as em75 does */
    float pos[3] = { position[0], position[1], position[2] };
    uint8_t species = mhfu_mem_read_u8(entity + MHFU_ENTITY_SPECIES);
    int base = *(volatile int8_t *)(MHFU_BASE_SPECIES + species);
    uint32_t owner = mhfu_call(MHFU_EFFECT_OWNER, entity);
    /* (entity, effect id, base species, owner, bone, const float *pos, mode) */
    return (int)mhfu_call(MHFU_EFFECT_SPAWN, entity, (uint32_t)eid, (uint32_t)base, owner,
                          (uint32_t)bone, (uint32_t)(uintptr_t)pos, 3);
}

int lb_spawn_effect(lua_State *L)
{
    lua_pushinteger(L, mhfu_fx_spawn((uint32_t)luaL_checkinteger(L, 1),
                                     (int)luaL_checkinteger(L, 2),
                                     (int)luaL_optinteger(L, 3, 0)));
    return 1;
}

/* ------------------------------------------------ clone combat driver
 * The engine ticks AI and resolves attacks only for registry-listed monsters, so
 * a clone in extra RAM roams without attacking. This ai_step prefix, fired for
 * the native on the game thread, runs each clone's AI tick and attack resolver
 * inline, the same cadence the native gets. */

/* The live clones, pushed from Lua each tick (mhfu.clones_set); read by the
 * driver and the combat-node dispatch. */
static uint32_t      g_clones[12];
static volatile int  g_clone_count  = 0;
static volatile int  g_clone_resolve = 0;

/* Drives only when fired for the native (low RAM): a clone's own tick re-enters
 * this prefix and must not recurse. */
static void clone_combat_step(const mhfu_bigmonster_ai_step_ctx_t *ctx)
{
    if (!g_clone_resolve) return;
    if (ctx->entity_ptr >= MHFU_USER_RAM_END) return;   /* clone re-entry: bail (no recursion) */
    int clone_count = g_clone_count;
    static int log_tick = 0;
    int log_now = ((log_tick++ % 180) == 0);   /* ~ every 3 s @60fps */
    if (log_now)
        mhfu_log("[clonecmb] fire nat=0x%08X resolve=%d count=%d c0=0x%08X",
                 (unsigned)ctx->entity_ptr, g_clone_resolve, clone_count,
                 clone_count > 0 ? (unsigned)g_clones[0] : 0u);
    for (int slot = 0; slot < clone_count; slot++) {
        uint32_t clone = g_clones[slot];
        if (clone >= MHFU_USER_RAM_END && clone < MHFU_EXTRA_RAM_END) {
            uint8_t ai_state_before = mhfu_mem_read_u8(clone + MHFU_ENTITY_ANIM_SPEED);
            /* the clone's own AI picks and drives its attacks; the resolver lands
             * the active one. Do not force a fixed action. */
            mhfu_call(MHFU_AI_TICK, clone);           /* AI: aggro + attack patterns */
            mhfu_call(MHFU_ATTACK_RESOLVER, clone);   /* resolve active attack -> damage */
            if (log_now && slot == 0)
                mhfu_log("[clonecmb]  c0=0x%08X AISTATE %d->%d 0x33C=%d eng=%d",
                         (unsigned)clone, ai_state_before, mhfu_mem_read_u8(clone + MHFU_ENTITY_ANIM_SPEED),
                         mhfu_mem_read_u8(clone + MHFU_ENTITY_ATTACK_GATE),
                         (int)mhfu_mem_read_u32(clone + MHFU_ENTITY_ENGAGE));
        }
    }
}
/* The ai_step detour installs on the first enable, so a script that never enables it
 * leaves the AI tick unpatched. Experimental: the re-entered AI tick can misalign the
 * stack for the engine's VFPU transform code, which then crashes. */
int lb_clone_combat(lua_State *L)
{
    int enable = lua_toboolean(L, 1);
    g_clone_resolve = enable;
    if (!enable) return 0;
    /* again is a no-op once it took; a failure is retried on the next enable */
    mhfu_hook_rc_t result = mhfu_on_bigmonster_ai_step(clone_combat_step, 50, MHFU_LUA_HOST_ID);
    if (result != MHFU_HOOK_OK) mhfu_log("[clonecmb] ai_step not subscribed (rc=%d)", (int)result);
    return 0;
}
int lb_clones_set(lua_State *L)
{
    int count = 0;
    if (lua_istable(L, 1)) {
        int len = (int)lua_rawlen(L, 1);
        for (int position = 1; position <= len && count < 12; position++) {
            lua_rawgeti(L, 1, position);
            uint32_t clone = (uint32_t)lua_tointeger(L, -1);
            lua_pop(L, 1);
            if (clone) g_clones[count++] = clone;
        }
    }
    g_clone_count = count;
    return 0;
}

/* ------------------------------------------------ clone combat nodes
 * A monster damages the player only while it owns a node in the per-frame
 * collision list. The engine builds each managed combatant's node every frame
 * with the builder (collision global, entity, idx); its gate is the section check
 * a clone already passes, and the node is per-frame, so teardown is the engine's.
 *
 * The per-frame drive calls the per-monster processor through a function-pointer
 * field of the monster manager. Swapping that field is a data write, so it takes
 * without a JIT-cold window: it points at a wrapper that calls the processor, then
 * builds and populates the clones' nodes in the same frame. */
#define COMBAT_IDX 0x0Eu            /* the idx the native's own call passes */
static volatile int g_combat_nodes = 0;

/* the fn-ptr the per-frame drive calls, and the processor it normally holds */
#define MGR_PROC_SLOT mhfu_hook_address(MHFU_HOOK_COMBAT_PROCESSOR, 0)
#define MGR_PROC_ORIG MHFU_MONSTER_PROCESSOR
static uint32_t g_combat_stub = 0;

/* incremented once per drive (frame) */
#define MGR_FRAME_CTR (MHFU_MONSTER_MANAGER_SINGLETON + MHFU_MONSTER_MANAGER_FRAME_COUNTER)
/* The engine never removes a node we add, so a clone gets one only while it has
 * none (building every frame floods the pool). */
static uint32_t find_node(uint32_t world, uint32_t entity)
{
    uint32_t node = mhfu_mem_read_u32(world + MHFU_COLLISION_WORLD_LIST_HEAD);
    for (int hops = 0; hops < 96 && node >= MHFU_MAIN_RAM && node < MHFU_EXTRA_RAM_END; hops++) {
        if (mhfu_mem_read_u32(node + MHFU_COLLISION_NODE_ENTITY) == entity) return node;
        node = mhfu_mem_read_u32(node + MHFU_COLLISION_NODE_NEXT);
    }
    return 0;
}
/* The first node whose entity backref is a low-RAM (native) monster = the fully
 * engine-populated template. */
static uint32_t find_native_node(uint32_t world)
{
    uint32_t node = mhfu_mem_read_u32(world + MHFU_COLLISION_WORLD_LIST_HEAD);
    for (int hops = 0; hops < 96 && node >= MHFU_MAIN_RAM && node < MHFU_EXTRA_RAM_END; hops++) {
        uint32_t entity = mhfu_mem_read_u32(node + MHFU_COLLISION_NODE_ENTITY);
        if (entity >= MHFU_MAIN_RAM && entity < MHFU_USER_RAM_END && mhfu_mem_read_u8(entity + MHFU_ENTITY_SPECIES) == MHFU_MONSTER_TIGREX) return node;
        node = mhfu_mem_read_u32(node + MHFU_COLLISION_NODE_NEXT);
    }
    return 0;
}
/* The wrapper's post, after the processor, on the game thread. */
static void combat_node_post(mhfu_regs_t *regs)
{
    (void)regs;
    if (!g_combat_nodes) return;
    static uint32_t last_frame = 0xFFFFFFFFu;
    uint32_t frame = mhfu_mem_read_u32(MGR_FRAME_CTR);
    if (frame == last_frame) return;            /* once per frame */
    last_frame = frame;
    uint32_t world = mhfu_mem_read_u32(MHFU_COLLISION_WORLD_PTR);
    if (world < MHFU_MAIN_RAM || world >= MHFU_EXTRA_RAM_END) return;
    uint32_t native_node = find_native_node(world);
    if (!native_node) return;                          /* native not engaged yet */
    int clone_count = g_clone_count;
    static int log_tick = 0;
    if ((log_tick++ % 120) == 0)
        mhfu_log("[combatnode] dispatch frame=%u clones=%d count=%u natnode=0x%08X",
                 (unsigned)frame, clone_count, (unsigned)mhfu_mem_read_u32(world + MHFU_COLLISION_WORLD_NODE_COUNT),
                 (unsigned)native_node);
    for (int slot = 0; slot < clone_count; slot++) {
        uint32_t clone = g_clones[slot];
        if (clone < MHFU_USER_RAM_END || clone >= MHFU_EXTRA_RAM_END) continue;
        uint32_t clone_node = find_node(world, clone);
        if (!clone_node) { mhfu_call(MHFU_TIGREX_ATTACK_SPAWN, world, clone, COMBAT_IDX); clone_node = find_node(world, clone); }
        if (!clone_node || clone_node == native_node) continue;
        /* the bare builder leaves the node without the hitbox fields: copy the
         * native's, keep this node's links, rebind entity and position */
        uint32_t next_link = mhfu_mem_read_u32(clone_node + MHFU_COLLISION_NODE_NEXT);
        uint32_t prev_link = mhfu_mem_read_u32(clone_node + MHFU_COLLISION_NODE_PREV);
        for (uint32_t offset = 0; offset < MHFU_COLLISION_NODE_SIZE; offset += 4)
            mhfu_mem_write_u32(clone_node + offset, mhfu_mem_read_u32(native_node + offset));
        mhfu_mem_write_u32(clone_node + MHFU_COLLISION_NODE_NEXT, next_link);
        mhfu_mem_write_u32(clone_node + MHFU_COLLISION_NODE_PREV, prev_link);
        mhfu_mem_write_u32(clone_node + MHFU_COLLISION_NODE_ENTITY, clone);            /* entity backref = clone */
        mhfu_vec3_t position = mhfu_entity_pos(clone);
        mhfu_mem_write_f32(clone_node + MHFU_COLLISION_NODE_POSITION, position.x);
        mhfu_mem_write_f32(clone_node + MHFU_COLLISION_NODE_POSITION + 4, position.y);
        mhfu_mem_write_f32(clone_node + MHFU_COLLISION_NODE_POSITION + 8, position.z);
    }
}

/* Builds the wrapper once and re-points the field whenever it holds the original (a
 * quest reload reverts it). */
int lb_combat_swap(lua_State *L)
{
    (void)L;
    if (!g_combat_nodes) return 0;
    if (!g_combat_stub) {
        mhfu_wrap_t wrapper = {};
        wrapper.call = MGR_PROC_ORIG;
        wrapper.post = combat_node_post;
        wrapper.pc   = MGR_PROC_ORIG;
        g_combat_stub = mhfu_wrap_build(&wrapper);
        if (!g_combat_stub) { mhfu_log("[combatnode] cave exhausted"); return 0; }
    }
    if (mhfu_mem_read_u32(MGR_PROC_SLOT) != MGR_PROC_ORIG) return 0;
    const mhfu_hook_target_t target = {.owner = MHFU_LUA_HOST_ID, .stub = g_combat_stub};
    mhfu_hook_rc_t result = mhfu_hook_install(MHFU_HOOK_COMBAT_PROCESSOR, &target);
    mhfu_log("[combatnode] field swap @0x%08X -> 0x%08X: rc=%d",
             (unsigned)MGR_PROC_SLOT, (unsigned)g_combat_stub, (int)result);
    return 0;
}

int lb_combat_nodes(lua_State *L)
{
    g_combat_nodes = lua_toboolean(L, 1);
    return 0;
}
int lb_combat_register_all(lua_State *L) { (void)L; return 0; }
