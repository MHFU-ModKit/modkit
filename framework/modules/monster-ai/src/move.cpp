/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The move player (mhfu/move.h), stepped by em_vhook's slot-29 stub on the game thread.
 *
 *   play()      NEXT and PENDING in the block, then the step goes in (mhfu_em_step)
 *   step, AI frame 0: enter the carrier through ENTER_ACTION; the host step then runs its
 *               phase 0, which dispatches the carrier's own clip
 *   frame 1:    the move's entry to the executor: our clip on every part
 *   frame 2..:  attacks at their frames, the end checks, SKIP's choice
 *   end:        windowed attacks still live are ended; the step comes out once nothing is
 *               pending
 *   chain:      an end with a successor on the same carrier (mhfu_em_chain) ends the attacks and
 *               dispatches the successor's entry in that AI frame, the carrier not entered
 *
 * The step is in from the wrapped species' spawn: each AI frame it takes a reaction em_vhook
 * replaced (mhfu_em_react) by starting the registered move on the carrier the replacement
 * entered, then runs the move player. A move asked for while the tail cut waits for its drop
 * (mhfu_em_cut_waits) starts after it. The brain, right before it, finds the monster events and
 * may hand the replaced reaction another move (mhfu_move_react_take).
 *
 * An attack node is ended through its own end state (ATTACK_NODE_VTABLE.END): it stops being
 * tested at once, and the collision world deletes it on its next update. Only a node that is
 * still ours is touched: the vtable read at the spawn, our entity as owner, live, and not the
 * address a later spawn of this move got.
 *
 * The block lives in partition memory, like em_vhook's, because thread stacks reach into the
 * PRX image; nothing but its pointer is kept here. The step never logs: it runs inside the
 * engine's AI step. */
#include "mhfu/move.h"
#include "mhfu/call.h"
#include "mhfu/em_vhook.h"
#include "mhfu/memory.h"
#include "mhfu/log.h"
#include "mhfu/events.h"
#include "addresses.gen.h"
#include "internal.h"
#include "monster_ai_internal.h"
#include <stddef.h>

#ifndef MHFU_HOST
#include <pspsysmem.h>
#endif

#define OWNER "mhfu_move"
#define NEVER 0xFFFFFFFFu
#define STOP  2u            /* PENDING: end the running move */
#define REACT_MAIN 4        /* em75's reactions */
/* em75's flinch pairs: REACTION_CHECK code 12 by part and posture */
#define FLINCH_SUBS ((1u << 0) | (1u << 1) | (1u << 5) | (1u << 6) | (1u << 8))
#define ALL_PARTS 0xFFu
#define ENRAGED 0x20u       /* ENTITY.FLAGS */
#define PLAYS 1u            /* CLIP_BLOCK.FLAGS */
#define LOOPS 2u

static_assert(sizeof(mhfu_move_attack_t) == MHFU_MOVE_ATTACK_SIZE, "MOVE_ATTACK layout");
static_assert(offsetof(mhfu_move_attack_t, id) == MHFU_MOVE_ATTACK_ID, "MOVE_ATTACK layout");
static_assert(offsetof(mhfu_move_attack_t, end) == MHFU_MOVE_ATTACK_END, "MOVE_ATTACK layout");
static_assert(offsetof(mhfu_move_attack_t, bone) == MHFU_MOVE_ATTACK_BONE, "MOVE_ATTACK layout");
static_assert(offsetof(mhfu_move_attack_t, yaw) == MHFU_MOVE_ATTACK_YAW, "MOVE_ATTACK layout");
static_assert(sizeof(mhfu_move_t) == MHFU_MOVE_SIZE, "MOVE layout");
static_assert(offsetof(mhfu_move_t, carrier_main) == MHFU_MOVE_CARRIER_MAIN, "MOVE layout");
static_assert(offsetof(mhfu_move_t, back_mode) == MHFU_MOVE_BACK_MODE, "MOVE layout");
static_assert(offsetof(mhfu_move_t, attack_count) == MHFU_MOVE_ATTACK_COUNT, "MOVE layout");
static_assert(offsetof(mhfu_move_t, attacks) == MHFU_MOVE_ATTACKS, "MOVE layout");
static_assert(offsetof(mhfu_move_t, spawner) == MHFU_MOVE_SPAWNER, "MOVE layout");
static_assert(offsetof(mhfu_move_t, host_attacks) == MHFU_MOVE_HOST_ATTACKS, "MOVE layout");
static_assert(offsetof(mhfu_move_t, force) == MHFU_MOVE_FORCE, "MOVE layout");
static_assert(offsetof(mhfu_move_t, hold_script) == MHFU_MOVE_HOLD_SCRIPT, "MOVE layout");
static_assert(offsetof(mhfu_move_t, blend) == MHFU_MOVE_BLEND, "MOVE layout");
static_assert(offsetof(mhfu_move_t, start) == MHFU_MOVE_START, "MOVE layout");
static_assert(offsetof(mhfu_move_t, stop) == MHFU_MOVE_STOP, "MOVE layout");
static_assert(offsetof(mhfu_move_t, lead) == MHFU_MOVE_LEAD, "MOVE layout");
static_assert(offsetof(mhfu_move_t, leads) == MHFU_MOVE_LEADS, "MOVE layout");
static_assert(offsetof(mhfu_move_t, near_frames) == MHFU_MOVE_NEAR_FRAMES, "MOVE layout");
static_assert(offsetof(mhfu_move_t, near) == MHFU_MOVE_NEAR, "MOVE layout");
static_assert(MHFU_MOVE_MAX_NEAR == MHFU_MOVE_NEAR_FRAMES_COUNT, "MOVE layout");
static_assert(MHFU_MOVE_ATTACKS_COUNT == MHFU_MOVE_MAX_ATTACKS, "MOVE layout");
static_assert(sizeof(mhfu_move_state_t) == MHFU_MOVE_STATE_SIZE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, state) == MHFU_MOVE_STATE_STATE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, entity) == MHFU_MOVE_STATE_ENTITY, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, end_pair) == MHFU_MOVE_STATE_END_PAIR, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, end_frame) == MHFU_MOVE_STATE_END_FRAME, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, node) == MHFU_MOVE_STATE_NODE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, peak) == MHFU_MOVE_STATE_PEAK, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, spawn_node) == MHFU_MOVE_STATE_SPAWN_NODE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, move) == MHFU_MOVE_STATE_MOVE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, next) == MHFU_MOVE_STATE_NEXT, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, next_entity) == MHFU_MOVE_STATE_NEXT_ENTITY, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, node_vtable) == MHFU_MOVE_STATE_NODE_VTABLE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, ended_frame) == MHFU_MOVE_STATE_ENDED_FRAME, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, ended_state) == MHFU_MOVE_STATE_ENDED_STATE, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, steer) == MHFU_MOVE_STATE_STEER, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, react) == MHFU_MOVE_STATE_REACT, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, react_steer) == MHFU_MOVE_STATE_REACT_STEER, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, react_entity) == MHFU_MOVE_STATE_REACT_ENTITY, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, react_part) == MHFU_MOVE_STATE_REACT_PART, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, reactions) == MHFU_MOVE_STATE_REACTIONS, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, react_pair) == MHFU_MOVE_STATE_REACT_PAIR, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, waited) == MHFU_MOVE_STATE_WAITED, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, events) == MHFU_MOVE_STATE_EVENTS, "MOVE_STATE layout");
static_assert(offsetof(mhfu_move_state_t, end_counts) == MHFU_MOVE_STATE_END_COUNTS,
              "MOVE_STATE layout");
static_assert(sizeof(mhfu_steer_t) == MHFU_STEER_PARAMS_SIZE, "STEER_PARAMS layout");
static_assert(offsetof(mhfu_steer_t, dir) == MHFU_STEER_PARAMS_DIR, "STEER_PARAMS layout");
static_assert(offsetof(mhfu_steer_t, win_from) == MHFU_STEER_PARAMS_WIN_FROM, "STEER_PARAMS layout");
static_assert(offsetof(mhfu_steer_t, win_to) == MHFU_STEER_PARAMS_WIN_TO, "STEER_PARAMS layout");
static_assert(offsetof(mhfu_steer_t, hold) == MHFU_STEER_PARAMS_HOLD, "STEER_PARAMS layout");
static_assert(sizeof(mhfu_steer_speed_t) == MHFU_STEER_SPEED_SIZE, "STEER_SPEED layout");
static_assert(offsetof(mhfu_steer_speed_t, percent) == MHFU_STEER_SPEED_PERCENT, "STEER_SPEED layout");
static_assert(sizeof(mhfu_travel_sample_t) == MHFU_TRAVEL_SAMPLE_SIZE, "TRAVEL_SAMPLE layout");
static_assert(offsetof(mhfu_travel_sample_t, z) == MHFU_TRAVEL_SAMPLE_Z, "TRAVEL_SAMPLE layout");
static_assert(sizeof(mhfu_steer_lunge_t) == MHFU_STEER_LUNGE_SIZE, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, hi) == MHFU_STEER_LUNGE_HI, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, near) == MHFU_STEER_LUNGE_NEAR, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, span) == MHFU_STEER_LUNGE_SPAN, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, base) == MHFU_STEER_LUNGE_BASE, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, range) == MHFU_STEER_LUNGE_RANGE, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, sight) == MHFU_STEER_LUNGE_SIGHT, "STEER_LUNGE layout");
static_assert(offsetof(mhfu_steer_lunge_t, at) == MHFU_STEER_LUNGE_AT, "STEER_LUNGE layout");
static_assert(sizeof(mhfu_steer_spec_t) == MHFU_STEER_SPEC_SIZE, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, key_count) == MHFU_STEER_SPEC_KEY_COUNT, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, stuck_main) == MHFU_STEER_SPEC_STUCK_MAIN, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, keys) == MHFU_STEER_SPEC_KEYS, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, sample_count) == MHFU_STEER_SPEC_SAMPLE_COUNT,
              "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, lunge) == MHFU_STEER_SPEC_LUNGE, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, samples) == MHFU_STEER_SPEC_SAMPLES, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, turn_count) == MHFU_STEER_SPEC_TURN_COUNT,
              "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, turns) == MHFU_STEER_SPEC_TURNS, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, along) == MHFU_STEER_SPEC_ALONG, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, extra_count) == MHFU_STEER_SPEC_EXTRA_COUNT,
              "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, speed_count) == MHFU_STEER_SPEC_SPEED_COUNT,
              "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, settles) == MHFU_STEER_SPEC_SETTLES, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, extras) == MHFU_STEER_SPEC_EXTRAS, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, speeds) == MHFU_STEER_SPEC_SPEEDS, "STEER_SPEC layout");
static_assert(offsetof(mhfu_steer_spec_t, slides) == MHFU_STEER_SPEC_SLIDES, "STEER_SPEC layout");
static_assert(sizeof(mhfu_steer_state_t) == MHFU_STEER_STATE_SIZE, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, now) == MHFU_STEER_STATE_NOW, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, base) == MHFU_STEER_STATE_BASE, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, yaw0) == MHFU_STEER_STATE_YAW0, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, wall) == MHFU_STEER_STATE_WALL, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, cursor) == MHFU_STEER_STATE_CURSOR, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, yaw) == MHFU_STEER_STATE_YAW, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, way) == MHFU_STEER_STATE_WAY, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, sight_x) == MHFU_STEER_STATE_SIGHT_X, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, sight_z) == MHFU_STEER_STATE_SIGHT_Z, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, lunge_x) == MHFU_STEER_STATE_LUNGE_X, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, lunge_z) == MHFU_STEER_STATE_LUNGE_Z, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, keep) == MHFU_STEER_STATE_KEEP, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, blend) == MHFU_STEER_STATE_BLEND, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, ramp) == MHFU_STEER_STATE_RAMP, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, turn_scale) == MHFU_STEER_STATE_TURN_SCALE,
              "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, stood) == MHFU_STEER_STATE_STOOD, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, rate) == MHFU_STEER_STATE_RATE, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, paced) == MHFU_STEER_STATE_PACED, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, settle.turn) == MHFU_STEER_STATE_SETTLE, "STEER_STATE layout");
static_assert(offsetof(mhfu_steer_state_t, settle.slide) == MHFU_STEER_STATE_SLIDE, "STEER_STATE layout");

/* --- the engine ------------------------------------------------------------------------- */

#ifndef MHFU_HOST
static void enter(uint32_t ent, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    mhfu_call(MHFU_ENTER_ACTION, ent, main_state, sub_state, mode);
}
/* a2 the blend, 0 the row's, as the hub handlers pass it, negative without root motion while it
 * lasts (ROOT_MOTION); a3 the clip's start frame, 0 the row's */
static void execute(uint32_t ent, uint32_t entry, int32_t blend, uint32_t start)
{
    mhfu_call(MHFU_ACTION_EXECUTOR, ent, entry, (uint32_t)blend, start);
}
/* natives pass *COLLISION_WORLD_PTR as the unused first argument */
static uint32_t spawn(uint32_t spawner, uint32_t ent, uint32_t id)
{
    return mhfu_call(spawner, mhfu_mem_read_u32(MHFU_COLLISION_WORLD_PTR), ent, id);
}
static void project(uint32_t ent, uint32_t bone, uint32_t kind, uint32_t variant,
                    uint32_t pitch, uint32_t yaw)
{
    mhfu_call(MHFU_PROJECTILE_SPAWN, mhfu_mem_read_u32(MHFU_COLLISION_WORLD_PTR), ent, bone, kind,
              variant, pitch, yaw);
}
static void flame(uint32_t ent, uint32_t bone, uint32_t kind)
{
    mhfu_call(MHFU_FLAME_SPAWN, ent, bone, kind, 0);
}
static void end_node(uint32_t node, uint32_t vtable)
{
    mhfu_call(mhfu_mem_read_u32(vtable + MHFU_ATTACK_NODE_VTABLE_END), node);
}
#else
extern "C" void     mhfu_host_enter(uint32_t ent, uint32_t main_state, uint32_t sub_state,
                                     uint32_t mode);
extern "C" void     mhfu_host_execute(uint32_t ent, uint32_t entry, uint32_t blend,
                                       uint32_t start);
extern "C" uint32_t mhfu_host_spawn(uint32_t spawner, uint32_t ent, uint32_t id);
extern "C" void     mhfu_host_project(uint32_t ent, uint32_t bone, uint32_t kind, uint32_t variant,
                                       uint32_t pitch, uint32_t yaw);
extern "C" void     mhfu_host_flame(uint32_t ent, uint32_t bone, uint32_t kind);
extern "C" void     mhfu_host_end(uint32_t node, uint32_t vtable);
static void     enter(uint32_t ent, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    mhfu_host_enter(ent, main_state, sub_state, mode);
}
static void     execute(uint32_t ent, uint32_t entry, uint32_t blend, uint32_t start)
{
    mhfu_host_execute(ent, entry, blend, start);
}
static uint32_t spawn(uint32_t spawner, uint32_t ent, uint32_t id)
{
    return mhfu_host_spawn(spawner, ent, id);
}
static void     project(uint32_t ent, uint32_t bone, uint32_t kind, uint32_t variant,
                        uint32_t pitch, uint32_t yaw)
{
    mhfu_host_project(ent, bone, kind, variant, pitch, yaw);
}
static void flame(uint32_t ent, uint32_t bone, uint32_t kind) { mhfu_host_flame(ent, bone, kind); }
static void     end_node(uint32_t node, uint32_t vtable) { mhfu_host_end(node, vtable); }
extern "C" void *mhfu_host_at(uint32_t addr);
#endif

/* game memory a steer may read and write directly */
static void *direct(uint32_t addr)
{
#ifndef MHFU_HOST
    return (void *)addr;
#else
    return mhfu_host_at(addr);
#endif
}

static volatile mhfu_move_state_t *g_state;

static uint32_t pair_of(uint32_t ent)
{
    return ((uint32_t)mhfu_mem_read_u8(ent + MHFU_ENTITY_MAIN_STATE) << 8)
         | mhfu_mem_read_u8(ent + MHFU_ENTITY_SUB_STATE);
}
static uint32_t clip_block(uint32_t ent, int part)
{
    return ent + MHFU_ENTITY_CLIP_BLOCKS + (uint32_t)part * MHFU_CLIP_BLOCK_SIZE;
}
static uint32_t carrier(void)
{
    return ((uint32_t)g_state->move.carrier_main << 8) | g_state->move.carrier_sub;
}

extern "C" uint32_t mhfu_move_target_pos(uint32_t entity)
{
    uint32_t target = mhfu_mem_read_u32(entity + MHFU_ENTITY_TARGET);
    if (!target || !mhfu_mem_valid(target)) target = MHFU_PLAYER_ENTITY;
    return target + MHFU_ENTITY_POSITION;
}

extern "C" uint16_t mhfu_move_yaw(uint32_t entity)
{
    const bool playing = g_state && g_state->entity == entity && g_state->state == MHFU_MOVE_PLAYING;
    return playing ? g_state->steer.base : mhfu_mem_read_u16(entity + MHFU_ENTITY_YAW);
}

extern "C" int16_t mhfu_move_angle(uint32_t entity)
{
    const float *position = (const float *)direct(entity + MHFU_ENTITY_POSITION);
    const mhfu_vec3_t *target = (const mhfu_vec3_t *)direct(mhfu_move_target_pos(entity));
    if (!position) return 0;
    return mhfu_steer_angle(position, target, mhfu_move_yaw(entity));
}

/* How far off x and z the monster stands; -1 where that cannot be read */
static float gap(uint32_t ent, const volatile float *x, const volatile float *z)
{
    const float *position = (const float *)direct(ent + MHFU_ENTITY_POSITION);
    if (!position || !x) return -1;
    const float delta_x = *x - position[0], delta_z = *z - position[2];
    return __builtin_sqrtf(delta_x * delta_x + delta_z * delta_z);
}

static float target_gap(uint32_t ent)
{
    const mhfu_vec3_t *target = (const mhfu_vec3_t *)direct(mhfu_move_target_pos(ent));
    return target ? gap(ent, &target->x, &target->z) : -1;
}

/* YAW along the clip's turn and the spec's mode, POSITION along its travel; the wall result
 * (mhfu/steer.h). Part 0 holds the root, whose motion the turn's keys go with. This runs before
 * ROOT_MOTION, WALL_COLLIDE and GROUND_QUERY in the same AI frame, so a position written here is
 * pushed out of walls and set on the floor as the root motion is. */
static int steer(uint32_t ent)
{
    uint32_t block = clip_block(ent, 0);
    void *entity_memory = direct(ent);
    if (!entity_memory) return MHFU_STEER_GO;
    const mhfu_vec3_t *target = (const mhfu_vec3_t *)direct(mhfu_move_target_pos(ent));
    mhfu_steer_clip_t clip;
    clip.start = (float)g_state->move.start;
    clip.cursor = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_PHASE);
    clip.loop_start = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_LOOP_START);
    clip.end = g_state->clip_end[0];
    clip.speed = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_SPEED);
    clip.blend = (int32_t)mhfu_mem_read_u32(block + MHFU_CLIP_BLOCK_BLEND);
    clip.lead.x = g_state->move.lead.x;
    clip.lead.z = g_state->move.lead.z;
    clip.leads = g_state->move.leads;
    clip.still = g_state->move.blend < 0;
    return mhfu_steer_move(entity_memory, target, &g_state->steer, g_state->frames, &clip);
}

/* ENTITY.CLIP_RATE as the engine has it this AI frame: MONSTER_STEP puts the rage row's back before
 * the step while the monster is enraged, and leaves a calm one's alone. */
static void read_rate(uint32_t ent)
{
    const bool enraged = mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & ENRAGED;
    g_state->steer.rate = enraged ? mhfu_mem_read_f32(ent + MHFU_ENTITY_CLIP_RATE) : 1.0f;
}

/* The engine drops PLAYS for the AI frame a loop starts over in, which the carrier's handler takes
 * for the clip's end: not where something else ends the move. */
static void go_round(uint32_t block)
{
    const uint16_t flags = mhfu_mem_read_u16(block + MHFU_CLIP_BLOCK_FLAGS);
    if ((flags & (PLAYS | LOOPS)) == LOOPS
        && (g_state->move.length || g_state->move.near_how & (MHFU_MOVE_NEAR_PAST | MHFU_MOVE_NEAR_COVERS)))
        mhfu_mem_write_u16(block + MHFU_CLIP_BLOCK_FLAGS, flags | PLAYS);
}

/* the clip plays at `percent` of the engine's rate; 100 gives that back */
static void pace(uint32_t ent, uint16_t percent)
{
    if (percent == 100 && !g_state->steer.paced) return;
    mhfu_mem_write_f32(ent + MHFU_ENTITY_CLIP_RATE, g_state->steer.rate * (float)percent / 100.0f);
    g_state->steer.paced = percent != 100;
}

/* FROM as the monster stands now; a walk that KEEPS the way of the move before it adds to that */
static void measure(uint32_t ent)
{
    const uint32_t walks = g_state->move.near_how & MHFU_MOVE_NEAR_WALKS;
    float *from = const_cast<float *>(g_state->from);
    if (walks != MHFU_MOVE_NEAR_WALKS) from[2] = target_gap(ent);
    if (walks & MHFU_MOVE_NEAR_COVERS)
        from[2] += (float)(int16_t)g_state->move.near * mhfu_mem_read_f32(ent + MHFU_ENTITY_SIZE_SCALE);
    if (const float *position = (const float *)direct(ent + MHFU_ENTITY_POSITION)) {
        from[0] = position[0];
        from[1] = position[2];
    }
}

static uint32_t step(uint32_t ent);

/* the roar, the hub and the AI script's combat entry still to come (SET_COMBAT_MODE) */
static int noticing(uint32_t ent)
{
    mhfu_monster_state_t monster_state;
    return mhfu_monster_state(ent, &monster_state) && monster_state.noticing;
}

/* puts `attack` in the game: the attack's node, 0 refused; 0 for the rest, which the game ends itself */
static uint32_t launch(uint32_t ent, const mhfu_move_attack_t *attack)
{
    const uint32_t kind = attack->id & 0xFFu, variant = attack->id >> 8;
    if (!attack->bone)
        return spawn(g_state->move.spawner ? g_state->move.spawner : MHFU_TIGREX_ATTACK_SPAWN, ent,
                     attack->id);
    if (variant == MHFU_MOVE_FLAME)
        flame(ent, attack->bone, kind);
    else
        /* the spawner adds YAW, which holds the clip's own turn: a projectile leaves along `base` */
        project(ent, attack->bone, kind, variant, attack->end,
                (uint32_t)(int16_t)(attack->yaw * 0x100 + mhfu_move_yaw(ent)
                                    - mhfu_mem_read_u16(ent + MHFU_ENTITY_YAW)));
    return 0;
}

/* an attack with a window; the game ends projectiles and flames itself */
static int ends(const mhfu_move_attack_t *attack) { return attack->end && !attack->bone; }

/* attack i's node, if it is still ours and live, through its end state */
static void end_attack(int attack_index, uint32_t ent)
{
    uint32_t node = g_state->spawn_node[attack_index];
    if (!node || g_state->ended_frame[attack_index] != NEVER) return;
    g_state->ended_frame[attack_index] = g_state->frames;
    uint8_t state = 0xFF;
    int reused = 0;
    for (int other_index = 0; other_index < g_state->move.attack_count; other_index++)
        if (other_index != attack_index && g_state->spawn_node[other_index] == node
            && g_state->spawn_frame[other_index] != NEVER
            && g_state->spawn_frame[other_index] > g_state->spawn_frame[attack_index])
            reused = 1;
    if (!reused && mhfu_mem_read_u32(node) == g_state->node_vtable[attack_index]
        && mhfu_mem_read_u32(node + MHFU_ATTACK_NODE_OWNER) == ent)
        state = mhfu_mem_read_u8(node + MHFU_ATTACK_NODE_STATE);
    g_state->ended_state[attack_index] = state;
    if (state != 0 && state != 0xFF) end_node(node, g_state->node_vtable[attack_index]);
}

static void end_attacks(uint32_t ent)
{
    for (int attack_index = 0; attack_index < g_state->move.attack_count; attack_index++)
        if (ends((const mhfu_move_attack_t *)&g_state->move.attacks[attack_index])) end_attack(attack_index, ent);
}

/* the one writer of MOVE_STATE.END: 0 clears it, a reason is counted once per move ended */
static void set_end(int why)
{
    g_state->end = (uint8_t)why;
    if (why >= 1 && why <= MHFU_MOVE_END_COUNT) g_state->end_counts[why - 1]++;
}

static void finish(int why, uint32_t pair)
{
    end_attacks(g_state->entity);
    mhfu_em_mute_events(0);
    pace(g_state->entity, 100);
    set_end(why);
    g_state->end_pair = (uint16_t)pair;
    g_state->end_frame = g_state->frames;
    g_state->skipping = 0;
    g_state->state = MHFU_MOVE_DONE;
}

static void set_settle(const mhfu_steer_settle_t &settle)
{
    g_state->steer.settle.turn = settle.turn;
    g_state->steer.settle.slide.x = settle.slide.x;
    g_state->steer.settle.slide.z = settle.slide.z;
}

static void copy_words(volatile void *dst, const volatile void *src, unsigned bytes)
{
    volatile uint32_t *to_words = (volatile uint32_t *)dst;
    const volatile uint32_t *from_words = (const volatile uint32_t *)src;
    for (unsigned word_index = 0; word_index < bytes / 4; word_index++)
        to_words[word_index] = from_words[word_index];
}

/* the move in g_state->move from its first frame on; 0 once it ended already */
static int begin(uint32_t ent)
{
    if (g_state->move.part >= MHFU_ENTITY_CLIP_BLOCKS_COUNT) g_state->move.part = 0;
    if (g_state->move.attack_count > MHFU_MOVE_MAX_ATTACKS)
        g_state->move.attack_count = MHFU_MOVE_MAX_ATTACKS;
    if (g_state->entity != ent) {
        g_state->entity = ent;
        read_rate(ent);
    }
    g_state->started++;
    g_state->frames = g_state->skipped = g_state->end_frame = 0;
    set_end(0);
    g_state->skipping = g_state->over = g_state->seen = g_state->let_pass = 0;
    g_state->end_pair = 0;
    g_state->steer.keep = 0;
    set_settle({0, {0, 0}});
    for (int clip_index = 0; clip_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; clip_index++) {
        g_state->node[clip_index] = 0;
        g_state->clip_end[clip_index] = g_state->peak[clip_index] = -1.0f;
    }
    for (int attack_index = 0; attack_index < MHFU_MOVE_MAX_ATTACKS; attack_index++) {
        g_state->spawn_frame[attack_index] = g_state->ended_frame[attack_index] = NEVER;
        g_state->spawn_cursor[attack_index] = -1.0f;
        g_state->spawn_node[attack_index] = g_state->node_vtable[attack_index] = 0;
        g_state->ended_state[attack_index] = 0;
    }
    uint32_t now = pair_of(ent);
    if (now != carrier()) {
        finish(MHFU_MOVE_END_REFUSED, now);
        return 0;
    }
    g_state->state = MHFU_MOVE_ENTERING;
    if (!g_state->move.host_attacks) mhfu_em_mute_events(ent);
    return 1;
}

static void start(uint32_t ent)
{
    copy_words(&g_state->move, &g_state->next, sizeof(mhfu_move_t));
    g_state->pending = 0;
    /* the notice has woken the AI script, and so has a hub's entry after a reaction: its next
     * pair would cut the carrier at once. Quiet it, as the stuck end does; the carrier's hand-back
     * wakes it again */
    enter(ent, g_state->next.carrier_main, g_state->next.carrier_sub, 0);
    mhfu_mem_write_u8(ent + MHFU_ENTITY_SCRIPT_WAKE, 0);
    begin(ent);
}

static void dispatch(uint32_t ent);

/* em_vhook entered the carrier in place of the reaction last frame; the host step has run the
 * carrier's phase 0 when PHASE moved on, so the clip goes in now, else at the next step */
static void react(uint32_t ent, uint32_t original)
{
    if (g_state->state == MHFU_MOVE_ENTERING || g_state->state == MHFU_MOVE_PLAYING)
        finish(MHFU_MOVE_END_REACTION, pair_of(g_state->entity));
    /* asked before the hit */
    if (g_state->pending && g_state->next_entity == ent) g_state->pending = 0;
    g_state->reactions++;
    g_state->react_pair = original;
    g_state->react_parts = mhfu_mem_read_u8(ent + MHFU_ENTITY_FLINCH_MASK);
    g_state->react_part = mhfu_mem_read_u8(ent + MHFU_ENTITY_MOST_DAMAGED_PART);
    copy_words(&g_state->move, &g_state->react, sizeof(mhfu_move_t));
    copy_words(&g_state->steer.next, &g_state->react_steer, sizeof(mhfu_steer_spec_t));
    if (begin(ent) && mhfu_mem_read_u8(ent + MHFU_ENTITY_PHASE)) dispatch(ent);
}

/* the host step ran the carrier's phase 0 last frame; now the clip goes in */
static void dispatch(uint32_t ent)
{
    uint32_t now = pair_of(ent);
    if (now != carrier()) { finish(MHFU_MOVE_END_PAIR, now); return; }
    const int32_t frames = g_state->move.blend;
    /* a move that leads takes the root motion of the blend over from the engine */
    execute(ent, g_state->move.entry, g_state->move.leads && frames > 0 ? -frames : frames, g_state->move.start);
    pace(ent, mhfu_steer_speed(&g_state->steer.next, (float)g_state->move.start));
    for (int clip_index = 0; clip_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; clip_index++) {
        g_state->node[clip_index] =
            mhfu_mem_read_u32(clip_block(ent, clip_index) + MHFU_CLIP_BLOCK_NODE);
        const uint32_t block = clip_block(ent, clip_index);
        const float end = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_END);
        g_state->clip_end[clip_index] = end;
        /* the engine would draw the end pose as soon as a step passes END: `play` ends the clip */
        if (!(mhfu_mem_read_u16(block + MHFU_CLIP_BLOCK_FLAGS) & LOOPS))
            mhfu_mem_write_f32(block + MHFU_CLIP_BLOCK_END, end + (float)MHFU_MOVE_HOLDS);
    }
    int32_t blend = (int32_t)mhfu_mem_read_u32(clip_block(ent, 0) + MHFU_CLIP_BLOCK_BLEND);
    g_state->steer.blend = (uint16_t)(blend < 0 ? 0 : blend > 0xFFFF ? 0xFFFF : blend);
    g_state->state = MHFU_MOVE_PLAYING;
    measure(ent);
    steer(ent);
}

static int crosses(float prev, float cursor, uint16_t frame)
{
    float frame_float = (float)frame;
    return prev < frame_float && frame_float <= cursor;
}

static void attacks(uint32_t ent, float prev, float cursor)
{
    for (int attack_index = 0; attack_index < g_state->move.attack_count; attack_index++) {
        const mhfu_move_attack_t *attack =
            (const mhfu_move_attack_t *)&g_state->move.attacks[attack_index];
        if (g_state->spawn_frame[attack_index] == NEVER && crosses(prev, cursor, attack->frame)) {
            uint32_t node = launch(ent, attack);
            g_state->spawn_node[attack_index] = node;
            g_state->node_vtable[attack_index] = node && !attack->bone ? mhfu_mem_read_u32(node) : 0;
            g_state->spawn_frame[attack_index] = g_state->frames;
            g_state->spawn_cursor[attack_index] = cursor;
        }
        if (ends(attack) && g_state->spawn_frame[attack_index] != NEVER
            && crosses(prev, cursor, attack->end))
            end_attack(attack_index, ent);
    }
}

/* gives the clips their END back; one past it is left as the engine leaves it there, which the
 * carrier's handler waits for */
static void end_clips(uint32_t ent)
{
    for (int clip_index = 0; clip_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; clip_index++) {
        const uint32_t block = clip_block(ent, clip_index);
        const float end = g_state->clip_end[clip_index];
        if (mhfu_mem_read_u32(block + MHFU_CLIP_BLOCK_NODE) != g_state->node[clip_index]) continue;
        mhfu_mem_write_f32(block + MHFU_CLIP_BLOCK_END, end);
        if (mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_PHASE) <= end) continue;
        mhfu_mem_write_f32(block + MHFU_CLIP_BLOCK_PHASE, end);
        mhfu_mem_write_u16(block + MHFU_CLIP_BLOCK_FLAGS, 0);
    }
}

/* The step ended and em_vhook names a successor on the same carrier: it takes this AI frame, before
 * the host step, so the carrier's handler never sees the clip end (the hub would dispatch its own
 * clip) and is not entered again. The pair stays; the step's base is kept (steer.h). */
static int chain(uint32_t ent)
{
    mhfu_move_t next_move;
    const mhfu_steer_spec_t *next_spec;
    mhfu_steer_settle_t settle;
    const int next = mhfu_em_chain(ent, g_state->from[2] <= 0, &next_move, &next_spec, &settle);
    if (next < 0) g_state->over = 1;
    if (next <= 0) return 0;
    end_attacks(ent);
    mhfu_em_mute_events(0);
    copy_words(&g_state->move, &next_move, sizeof(next_move));
    copy_words(&g_state->steer.next, next_spec, sizeof(*next_spec));
    if (begin(ent)) {
        g_state->steer.keep = 1;
        set_settle(settle);
        dispatch(ent);
    }
    return 1;
}

/* 1 once the monster has gone the way FROM holds along its YAW */
static int covered(uint32_t ent)
{
    const float *position = (const float *)direct(ent + MHFU_ENTITY_POSITION);
    float *from = const_cast<float *>(g_state->from), sine, cosine;
    if (!position) return 0;
    mhfu_steer_sincos(mhfu_mem_read_u16(ent + MHFU_ENTITY_YAW), &sine, &cosine);
    from[2] -= (position[0] - from[0]) * sine + (position[2] - from[1]) * cosine;
    from[0] = position[0];
    from[1] = position[2];
    return from[2] <= 0;
}

/* 1 in the AI frame part's cursor comes from `last` to one of NEAR_FRAMES with the target near;
 * `furthest` is the furthest it had come before */
static int nears(uint32_t ent, uint32_t block, float furthest, float last, float cursor)
{
    const volatile mhfu_move_t *move = &g_state->move;
    if (move->near_how & MHFU_MOVE_NEAR_COVERS) {
        if (g_state->peak[move->part] >= (float)move->near_frames[0]) return covered(ent);
        measure(ent); /* the way starts there */
        return 0;
    }
    if (!move->near_frames[0]) return 0;
    const float away = target_gap(ent);
    const int past = move->near_how & MHFU_MOVE_NEAR_PAST && g_state->from[2] >= 0
                  && gap(ent, &g_state->from[0], &g_state->from[1]) > g_state->from[2];
    if ((away >= 0 && away < move->near * mhfu_mem_read_f32(ent + MHFU_ENTITY_SIZE_SCALE)) || past)
        g_state->seen = 1;
    else if (!(move->near_how & MHFU_MOVE_NEAR_ONCE))
        g_state->seen = 0;
    if (!g_state->seen) return 0;
    const float again = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_LOOP_START);
    for (int index = 0; index < MHFU_MOVE_MAX_NEAR; index++) {
        const float frame = (float)move->near_frames[index];
        /* a loop goes on from the frame it starts at without coming to it */
        if (frame && (cursor < last ? frame > last : last < frame && frame <= cursor)
            && (frame > again || furthest < frame))
            return g_state->let_pass++ >= move->near_how >> MHFU_MOVE_NEAR_PASS;
    }
    return 0;
}

/* 1 when the host step skips this frame */
static uint32_t play(uint32_t ent)
{
    g_state->frames++;
    uint32_t now = pair_of(ent);
    if (now != carrier()) { finish(MHFU_MOVE_END_PAIR, now); return 0; }
    int part = g_state->move.part;
    float prev = g_state->peak[part];
    /* an attack before START never spawns */
    const float before = (float)g_state->move.start - 1.0f;
    if (prev < before) prev = before;
    for (int clip_index = 0; clip_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; clip_index++) {
        uint32_t block = clip_block(ent, clip_index);
        float cur = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_PHASE);
        if (cur > g_state->clip_end[clip_index]) cur = g_state->clip_end[clip_index];
        go_round(block);
        if (mhfu_mem_read_u32(block + MHFU_CLIP_BLOCK_NODE) == g_state->node[clip_index]
            && cur > g_state->peak[clip_index])
            g_state->peak[clip_index] = cur;
    }
    uint32_t block = clip_block(ent, part);
    if (mhfu_mem_read_u32(block + MHFU_CLIP_BLOCK_NODE) != g_state->node[part]) {
        finish(MHFU_MOVE_END_LOST, now);
        return 0;
    }
    const float cursor = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_PHASE), last = g_state->steer.cursor;
    attacks(ent, prev, cursor);
    int wall = steer(ent);
    pace(ent, mhfu_steer_speed(&g_state->steer.now, mhfu_mem_read_f32(clip_block(ent, 0) + MHFU_CLIP_BLOCK_PHASE)));
    if (wall == MHFU_STEER_STUCK) {
        /* as the Tigrex charge ends on such a wall; the AI script waits for the hub after it */
        const volatile mhfu_steer_spec_t *steer_now = &g_state->steer.now;
        enter(ent, steer_now->stuck_main, steer_now->stuck_sub, steer_now->stuck_mode);
        mhfu_mem_write_u8(ent + MHFU_ENTITY_SCRIPT_WAKE, 0);
        finish(MHFU_MOVE_END_STUCK, pair_of(ent));
        return 0;
    }
    int done = !(mhfu_mem_read_u16(block + MHFU_CLIP_BLOCK_FLAGS) & PLAYS) || wall == MHFU_STEER_WALL
            || (cursor > g_state->clip_end[part] && cursor >= (float)g_state->move.stop);
    int timed = (g_state->move.length && g_state->frames >= g_state->move.length)
             || (g_state->move.stop && cursor >= (float)g_state->move.stop);
    if (nears(ent, block, prev, last, cursor)) {
        timed = 1;
        g_state->over = g_state->move.near_how & MHFU_MOVE_NEAR_OVER;
    }
    if (done || timed) {
        if (chain(ent)) return 0;
        if (g_state->move.back_main != MHFU_MOVE_NO_PAIR || timed) {
            int back = g_state->move.back_main != MHFU_MOVE_NO_PAIR;
            enter(ent, back ? g_state->move.back_main : g_state->move.carrier_main,
                  back ? g_state->move.back_sub : g_state->move.carrier_sub,
                  back ? g_state->move.back_mode : 0);
            /* the hub's entry wakes the AI script, which would pick a pair before the next move
             * starts, a frame on */
            if (g_state->move.hold_script && !g_state->over) mhfu_mem_write_u8(ent + MHFU_ENTITY_SCRIPT_WAKE, 0);
            finish(wall ? MHFU_MOVE_END_WALL : MHFU_MOVE_END_BACK, pair_of(ent));
            return 0;
        }
        /* the host step runs the carrier's last phase now; AFTER reads what it picked */
        end_clips(ent);
        end_attacks(ent);
        mhfu_em_mute_events(0);
        pace(ent, 100);
        set_end(wall ? MHFU_MOVE_END_WALL : MHFU_MOVE_END_CLIP);
        g_state->end_frame = g_state->frames;
        g_state->skipping = 0;
        g_state->state = MHFU_MOVE_AFTER;
        return 0;
    }
    if (!g_state->move.skip || mhfu_mem_read_u8(ent + MHFU_ENTITY_HIT_PENDING)) {
        g_state->skipping = 0;
        return 0;
    }
    g_state->skipping = 1;
    g_state->skipped++;
    return 1;
}

static uint32_t step(uint32_t ent)
{
    if (ent == g_state->entity) read_rate(ent);   /* before the move paces it again */
    uint32_t original;
    uint32_t hits = mhfu_em_react_hits(&original);
    if (ent == g_state->react_entity && hits != g_state->react_seen) {
        g_state->react_seen = hits;
        react(ent, original);
        return 0;
    }
    uint32_t skip = 0;
    if (g_state->pending == STOP) {
        g_state->pending = 0;
        if (g_state->state == MHFU_MOVE_ENTERING || g_state->state == MHFU_MOVE_PLAYING)
            finish(MHFU_MOVE_END_STOPPED, pair_of(g_state->entity));
    } else if (g_state->pending && ent == g_state->next_entity) {
        if (mhfu_em_cut_waits(ent)) {
            /* the tail cut runs to its drop first */
        } else if (!g_state->next.force && noticing(ent) && g_state->waited < MHFU_MOVE_WAIT) {
            g_state->waited++;
        } else {
            if (g_state->state == MHFU_MOVE_ENTERING || g_state->state == MHFU_MOVE_PLAYING)
                finish(MHFU_MOVE_END_REPLACED, pair_of(g_state->entity));
            start(ent);
            return 0;
        }
    }
    if (ent == g_state->entity) {
        switch (g_state->state) {
        case MHFU_MOVE_ENTERING: dispatch(ent); break;
        case MHFU_MOVE_PLAYING:  skip = play(ent); break;
        case MHFU_MOVE_AFTER:
            g_state->end_pair = (uint16_t)pair_of(ent);
            g_state->state = MHFU_MOVE_DONE;
            break;
        default: break;
        }
    }
    return skip;
}

/* --- public ----------------------------------------------------------------------------- */

extern "C" void mhfu_move_init_spec(mhfu_move_t *move, uint16_t entry)
{
    uint8_t *bytes = (uint8_t *)move;
    for (unsigned byte_index = 0; byte_index < sizeof(*move); byte_index++) bytes[byte_index] = 0;
    move->entry = entry;
    move->carrier_main = MHFU_MOVE_HUB_MAIN;
    move->carrier_sub = MHFU_MOVE_HUB_SUB;
    move->back_main = MHFU_MOVE_NO_PAIR;
}

extern "C" int mhfu_move_play(uint32_t entity, const mhfu_move_t *move)
{
    if (!g_state || !move || !entity || !mhfu_em_installed()) return 0;
    g_state->pending = 0;
    copy_words(&g_state->next, move, sizeof(mhfu_move_t));
    g_state->next_entity = entity;
    g_state->waited = 0;
    g_state->pending = 1;
    mhfu_em_step(step);
    return 1;
}

extern "C" void mhfu_move_stop(void)
{
    if (!g_state || !mhfu_em_installed()) return;
    g_state->pending = STOP;
    mhfu_em_step(step);
}

extern "C" void mhfu_move_steer(const mhfu_steer_spec_t *steer_spec)
{
    if (!g_state || !steer_spec) return;
    copy_words(&g_state->steer.next, steer_spec, sizeof(mhfu_steer_spec_t));
}

extern "C" const volatile mhfu_move_state_t *mhfu_move_state(void) { return g_state; }

extern "C" int mhfu_move_react(int kind, uint32_t entity, const mhfu_move_t *move,
                               const mhfu_steer_spec_t *steer)
{
    if (!g_state || kind != MHFU_REACT_FLINCH) return 0;
    g_state->react_entity = 0;
    mhfu_em_react(0, 0, 0, 0, 0, 0, 0);
    if (!move || !entity) return 1;
    if (!mhfu_em_installed()) return 0;
    copy_words(&g_state->react, move, sizeof(mhfu_move_t));
    if (steer) copy_words(&g_state->react_steer, steer, sizeof(mhfu_steer_spec_t));
    else mhfu_steer_init_spec((mhfu_steer_spec_t *)&g_state->react_steer);
    g_state->react_kind = (uint8_t)kind;
    g_state->react_seen = mhfu_em_react_hits(0);
    g_state->react_entity = entity;
    mhfu_em_react(entity, REACT_MAIN, FLINCH_SUBS, MHFU_ENTITY_FLINCH_MASK, ALL_PARTS,
                  move->carrier_main, move->carrier_sub);
    mhfu_em_step(step);
    return 1;
}

extern "C" void mhfu_move_react_arm(uint32_t entity, uint8_t parts, uint8_t carrier_main,
                                    uint8_t carrier_sub)
{
    if (!g_state) return;
    if (!entity) {
        g_state->react_entity = 0;
        mhfu_em_react(0, 0, 0, 0, 0, 0, 0);
        return;
    }
    if (!g_state->react_entity) g_state->react_seen = mhfu_em_react_hits(0);
    g_state->react_kind = MHFU_REACT_FLINCH;
    g_state->react_entity = entity;
    mhfu_em_react(entity, REACT_MAIN, FLINCH_SUBS, MHFU_ENTITY_FLINCH_MASK, parts, carrier_main,
                  carrier_sub);
    mhfu_em_step(step);
}

extern "C" int mhfu_move_react_pending(uint32_t entity)
{
    return g_state && entity && entity == g_state->react_entity
        && mhfu_em_react_hits(0) != g_state->react_seen;
}

extern "C" void mhfu_move_react_take(const mhfu_move_t *move,
                                       const volatile mhfu_steer_spec_t *steer_spec)
{
    if (!g_state) return;
    copy_words(&g_state->react, move, sizeof(mhfu_move_t));
    copy_words(&g_state->react_steer, steer_spec, sizeof(mhfu_steer_spec_t));
}

/* em_vhook latched onto the species at this spawn (its handler runs first): the step goes in */
static void on_spawn(const mhfu_monster_spawn_ctx_t *ctx)
{
    (void)ctx;
    if (mhfu_em_installed()) mhfu_em_step(step);
}

static void on_quest(const mhfu_event_ctx_t *ctx)
{
    (void)ctx;
    /* em_vhook drops the step with the wrapped vtable; nothing carries over */
    g_state->pending = 0;
    g_state->state = MHFU_MOVE_IDLE;
    g_state->entity = g_state->next_entity = 0;
    g_state->react_entity = 0;
    mhfu_em_react(0, 0, 0, 0, 0, 0, 0);
}

#ifndef MHFU_HOST
extern "C" int mhfu_move_init(void)
{
    if (g_state) return 0;
    /* Low, as em_vhook's: High lands in the extra-RAM window */
    SceUID blk = sceKernelAllocPartitionMemory(2, OWNER, PSP_SMEM_Low,
                                               sizeof(mhfu_move_state_t) + 64, 0);
    if (blk < 0) {
        mhfu_log("[%s] partition alloc FAILED (%d)", OWNER, (int)blk);
        return -1;
    }
    uintptr_t block_address = ((uintptr_t)sceKernelGetBlockHeadAddr(blk) + 63) & ~(uintptr_t)63;
    g_state = (volatile mhfu_move_state_t *)block_address;
    volatile uint8_t *bytes = (volatile uint8_t *)g_state;
    for (unsigned byte_index = 0; byte_index < sizeof(mhfu_move_state_t); byte_index++)
        bytes[byte_index] = 0;
    g_state->magic = MHFU_MOVE_STATE_CANARY;
    mhfu_steer_init_spec((mhfu_steer_spec_t *)&g_state->steer.next);
    if (mhfu_on_quest_beginning(on_quest, 0, OWNER) != MHFU_HOOK_OK
        || mhfu_on_monster_spawned(on_spawn, 0, OWNER) != MHFU_HOOK_OK)
        mhfu_log("[%s] event registration failed", OWNER);
    mhfu_log("[%s] block @0x%08X", OWNER, (unsigned)block_address);
    int status = mhfu_monster_events_init();
    g_state->events = (uint32_t)(uintptr_t)mhfu_monster_events();
    return status;
}
#else
static mhfu_move_state_t g_host_block;
extern "C" int mhfu_move_init(void)
{
    g_state = &g_host_block;
    volatile uint8_t *bytes = (volatile uint8_t *)g_state;
    for (unsigned byte_index = 0; byte_index < sizeof(mhfu_move_state_t); byte_index++)
        bytes[byte_index] = 0;
    g_state->magic = MHFU_MOVE_STATE_CANARY;
    mhfu_steer_init_spec((mhfu_steer_spec_t *)&g_state->steer.next);
    return mhfu_monster_events_init();
}

/* host tests drive the step directly and reset between cases */
extern "C" uint32_t mhfu_move_host_step(uint32_t ent) { return step(ent); }
extern "C" void mhfu_move_host_quest(void) { on_quest(0); }
extern "C" void mhfu_move_host_spawn(void) { on_spawn(0); }
#endif
