/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * em_vhook: takes over a big monster's AI by wrapping five slots of its species
 * vtable. A species' AI is an overlay reached through a vtable in the EBOOT; the
 * slots are writable and re-read on every dispatch, and a wrapper that tail-calls
 * the original is indistinguishable from the original. Only a word is written.
 *
 *   slot 29, MONSTER_VTABLE.AI_STEP       the per-frame AI step, ~30.8/s
 *   slot 32, MONSTER_VTABLE.ENTER_ACTION  enters a behaviour pair:
 *                                         (entity, main, id, mode)
 *   slot 30, MONSTER_VTABLE.ANIM_EVENTS   the playing entry's events at clip frames:
 *                                         attacks, effects, sounds
 *   OBJ_VTABLE.BRAIN                      the per-frame brain around the AI step, which
 *                                         poses the joints (POSE_UPDATE, ATTACH)
 *   slot 53, MONSTER_VTABLE.QUERY         the species' answer to the AI script's switch_query:
 *                                         (entity, arg)
 *
 * The stubs read a config block on every dispatch, so all of this is retargetable
 * from Lua without a rebuild (public surface: mhfu/em_vhook.h):
 *
 *   SUBSTITUTION  slot-32 pre: the engine's own (main, id) is rewritten to a
 *                 declared pair before the species enter-action runs, which is
 *                 where a pair is provisioned (a charge gets its run budget
 *                 ENTITY.ACTION_BUDGET, then act_set writes the state cells), so
 *                 a substituted charge ends into the skid like a native one; a
 *                 pair written straight into the cells parks with its hitbox spent.
 *   REQUEST       the brain, first: a pair Lua wants entered now, issued on the game
 *                 thread in the next AI frame through the engine's dispatcher
 *                 (MHFU_ENTER_ACTION), so it is provisioned too.
 *   OWN ENTER     slot-32 pre, after the table: an AI script's `enter MHFU_OWN_MOVE_MAIN k`
 *                 is entered as own move k's carrier (em75's hub for an empty slot) and files the
 *                 request mhfu_em_play files, forced; the brain plays the move at the next AI
 *                 step. `enter MHFU_OWN_COMBO_MAIN k` is combo k's: the hub, its id filed, the
 *                 brain plays the combo's first move, and its THEN follows that chain in place. The
 *                 script's wake the hub raises inside the run is cleared by SCRIPT_TICK after
 *                 it, and move.cpp's start quiets the one the hub raises again, so the script's
 *                 next pair cannot cut the move; the carrier hands back once the move (and its
 *                 AFTER chain) ends, which wakes the script.
 *   CUT           the brain: while the tail cut waits for its drop (cut_waits), the
 *                 request, the plays and the rules wait, and the move player's start
 *                 with them; the events seen meanwhile reach the rules after the drop.
 *   TIP           OBJ_VTABLE.BRAIN post (wrap.h): the port's tip joints posed from
 *                 their carriers, after ATTACH and before the draw, until the drop.
 *   LOOK          the same post: the port's neck joints turned toward the target, pose and
 *                 world matrix, while a clip that looks plays (look_logic.h).
 *   BRAIN         slot-29 pre, in C (brain()): the pair's dwell, the target's
 *                 distance and the monster events (monster_events.cpp), then at most
 *                 one of: an own move asked for, the move of a rule on the flinch (or on
 *                 the break it made) whose reaction was replaced, the AFTER of one of
 *                 ours that ended, a rule
 *                 ("in pair P or own move M for N frames, or on event E or signal S,
 *                 target at [lo,hi), receding, every condition holding -> enter Q or play
 *                 own move M', change counters", cooldown, budget); the rules that play
 *                 nothing run first, all of them, in every AI frame;
 *                 last, the rules on the flinch arm the reaction replacement for the
 *                 host step that follows. Own moves sit in a registry by slot
 *                 (mhfu_em_move) and play through the move player (move.cpp) that same
 *                 AI frame. The board (counters, signals, broken parts) is the monster's.
 *   RAGE          the brain writes the engine's own rage levers, never the rage values: the
 *                 enrage and calm effects and Lua's queued request (ENTITY.FLAGS 0x400,
 *                 RAGE_TIMER), and the species' anger threshold raised once per monster.
 *   SEVER GATE    OBJ_VTABLE.CUT_GATE of the species: a wrapper (wrap.h, a vtable swap) that
 *                 refuses the tail cut at or above an HP percent and otherwise calls the
 *                 species' own gate.
 *   BUDGET        slot-32 post + slot-29 one-shot: the ENTITY.ACTION_BUDGET
 *                 override; the stubs carry it, but nothing arms it.
 *   CHARGE        the brain keeps a gauge, a charged state and a cooldown for the board's
 *                 monster, moved by the charge-up own moves it starts, the hits it takes and the
 *                 pairs it enters, and the transform own move it plays when the gauge is full; the
 *                 query slot's stub answers the AI script from the block's table (mhfu/charge.h):
 *                 a frame-free leaf returning answers[arg] for that monster and tail-calling the
 *                 species' own query for every other, a data write like the other slots.
 *   FATIGUE       the brain keeps a stamina for the board's monster, charged when it enters a
 *                 pair and when one of our own moves starts, and writes gauge A for the AI
 *                 script's if_gauge_a_low to read as "tired" (mhfu/fatigue.h).
 *   STEP          slot-29 pre: a C function per AI frame (mhfu_em_step), which may
 *                 take the frame from the host step; the move player's seam (move.cpp).
 *   MUTE          slot 30: one entity's animation events skipped (mhfu_em_mute_events),
 *                 so a clip of a port's own does not fire the host entry's attacks.
 *
 * The pre-hook rewrites the arguments, not the cells: act_set is the only writer
 * of the cells and runs from the (rewritten) arguments; neither the enter-action
 * (MHFU_EM75_ENTER_ACTION) nor a translator reads the cells first (the cells lead
 * only on the snapshot-restore path, MHFU_ACTION_RESTORE). The enter-action also
 * returns early without act_set (mode 3/4 while pinned), where pre-written cells
 * would leave the phase machine running an unprovisioned pair. So the stub
 * rewrites a1/a2 only and counts afterwards whether the cells took the pair
 * (`sub_landed`).
 *
 * Both stubs are branchless and the slot-29 one is frame-free: the engine parks
 * thread stacks inside the PRX image, so the stub keeps no frame of its own. Every
 * decision is a MOVN/MOVZ select; the slot-29 stub's calls are jalrs (the step's
 * target selected between the C step and a `jr ra` in our block) with ra and the
 * step's arguments spilled to config words. The C it calls (the brain, the step) has
 * frames, which the engine's AI thread takes fine; a C frame on the construction
 * thread is what broke. The slot-32 stub keeps a 16-byte hand-written frame (see
 * emv_build_act_stub).
 *
 * A slot's code is valid only while that species' overlay is resident, so we latch
 * onto the vtable of a big monster of the quest the engine spawned (latches()) and restore
 * on quest exit, dropping every rule, substitution and request with it. One config block per
 * latched vtable, not per entity; each monster of the species keeps its own dwell and distance
 * (dwell_of).
 */
#include "mhfu/call.h"
#include "mhfu/charge.h"
#include "mhfu/em_vhook.h"
#include "mhfu/entity.h"
#include "mhfu/events.h"
#include "mhfu/fatigue.h"
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "mhfu/own_species.h"
#include "mhfu/move.h"
#include "mhfu/monster_events.h"
#include "internal.h"
#include "monster_ai_internal.h"
#include "em_vhook_stubs.h"
#include "charge_logic.h"
#include "fatigue_logic.h"
#include "look_logic.h"
#include <stddef.h>
#include <string.h>

#ifndef MHFU_HOST
#include <pspsysmem.h>
#include "hooks.gen.h"
#endif

#define OWNER EMV_OWNER

/* The config block, field for field the layout em_vhook_stubs.h indexes by offset. */
typedef struct {
    uint8_t  from_mask, from_sub, to_main, to_sub;
    uint32_t left;
} cfg_sub_t;
typedef struct {
    uint8_t  from_mask, from_sub, to_main, to_sub, mode, flags;
    uint8_t  from_move, play_move;   /* own move slot + 1, 0 none (mhfu_em_rule_t) */
    uint32_t min_frames, min_distance_squared, max_distance_squared, left, fired, last_fire, cooldown;
    uint8_t  event, part, force, signal;  /* a monster event, 0 none; its part or MHFU_EM_ANY_PART;
                                        * a board signal + 1 */
    mhfu_em_op_t conds[MHFU_EM_CONDS], effects[MHFU_EM_EFFECTS];
} cfg_rule_t;
typedef struct {
    uint8_t  want_main, want_sub, armed, arm29;    /* +0x00 */
    uint32_t patch_off, patch_value, sink;            /* +0x04 */
    uint32_t ai_ticks, act_enters, last_pair;       /* +0x10 */
    uint32_t canary;                                /* +0x1C */
    uint32_t prev_pair, prev2_pair;                 /* +0x20 */
    uint32_t spare_28;                              /* +0x28 */
    uint32_t ra_spill, a_spill[4];                  /* +0x2C */
    uint32_t own_last, spare_44, brain_fires, own_enters;  /* +0x40 */
    uint32_t req_pending;                           /* +0x50 */
    uint8_t  req_main, req_sub, req_mode, spare_57; /* +0x54 */
    uint32_t req_done, req_result;                  /* +0x58 */
    cfg_sub_t subs[MHFU_EM_SUBS];                  /* +0x60 */
    uint32_t sub_hits, sub_landed, sub_last_in;     /* +0x80 */
    uint32_t sub_pending, sub_to_pending;           /* +0x8C */
    uint32_t ring_idx;                              /* +0x94 */
    uint32_t ring[MHFU_EM_RING];                   /* +0x98 */
    uint32_t step_fn, skip;                         /* +0xB8 */
    uint32_t mute_ent, muted;                       /* +0xC0 */
    uint32_t react_ent, react_mask;                 /* +0xC8 */
    uint8_t  react_main, react_to_main, react_to_sub, react_parts;  /* +0xD0 */
    uint32_t react_gate, react_hits, react_last;    /* +0xD4 */
    cfg_rule_t rules[MHFU_EM_RULES];               /* +0xE0 */
} em_vhook_cfg_t;

static_assert(offsetof(em_vhook_cfg_t, prev_pair)   == CFG_PREV,        "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, ra_spill)    == CFG_RA_SPILL,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, a_spill)     == CFG_A0_SPILL,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, brain_fires) == CFG_BRAIN_FIRES, "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, own_enters)  == CFG_OWN_ENTERS,  "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, own_last)    == CFG_OWN_LAST,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, req_pending) == CFG_REQ_PENDING, "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, req_main)    == CFG_REQ_MAIN,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, req_result)  == CFG_REQ_RESULT,  "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, subs)        == CFG_SUB_BASE,    "cfg layout");
static_assert(sizeof(cfg_sub_t)                     == SUB_STRIDE,      "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, sub_hits)    == CFG_SUB_HITS,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, sub_to_pending) == CFG_SUB_TO_PEND, "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, ring_idx)    == CFG_RING_IDX,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, ring)        == CFG_RING,        "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, rules)       == CFG_RULE_BASE,   "cfg layout");
static_assert(sizeof(cfg_rule_t)                    == RULE_STRIDE,     "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, step_fn)     == CFG_STEP_FN,     "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, skip)        == CFG_SKIP,        "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, mute_ent)    == CFG_MUTE_ENT,    "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, muted)       == CFG_MUTED,       "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_ent)   == CFG_REACT_ENT,   "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_mask)  == CFG_REACT_MASK,  "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_main)  == CFG_REACT_MAIN,  "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_to_sub) == CFG_REACT_TO_SUB, "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_parts) == CFG_REACT_PARTS, "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_gate)  == CFG_REACT_GATE,  "cfg layout");
static_assert(offsetof(em_vhook_cfg_t, react_last)  == CFG_REACT_LAST,  "cfg layout");
static_assert(sizeof(em_vhook_cfg_t)                == CFG_SIZE,        "cfg layout");
static_assert(offsetof(cfg_rule_t, min_frames) == MHFU_EM_RULE_MIN_FRAMES, "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, min_distance_squared)      == MHFU_EM_RULE_D2_LO,      "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, left)       == MHFU_EM_RULE_LEFT,       "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, last_fire)  == MHFU_EM_RULE_LAST_FIRE,  "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, cooldown)   == MHFU_EM_RULE_COOLDOWN,   "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, event)         == MHFU_EM_RULE_ON,         "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, part)       == MHFU_EM_RULE_PART,       "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, force)      == MHFU_EM_RULE_FORCE,      "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, signal)     == MHFU_EM_RULE_SIGNAL,     "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, conds)      == MHFU_EM_RULE_CONDS,      "EM_RULE layout");
static_assert(offsetof(cfg_rule_t, effects)    == MHFU_EM_RULE_EFFECTS,    "EM_RULE layout");
static_assert(sizeof(mhfu_em_op_t)             == MHFU_EM_OP_SIZE,         "EM_OP layout");
static_assert(offsetof(mhfu_em_op_t, arg)      == MHFU_EM_OP_ARG,          "EM_OP layout");
static_assert(offsetof(mhfu_em_op_t, value)    == MHFU_EM_OP_VALUE,        "EM_OP layout");
static_assert(sizeof(mhfu_em_board_t)          == MHFU_EM_BOARD_SIZE,      "EM_BOARD layout");
static_assert(offsetof(mhfu_em_board_t, signals) == MHFU_EM_BOARD_SIGNALS, "EM_BOARD layout");
static_assert(offsetof(mhfu_em_board_t, broken) == MHFU_EM_BOARD_BROKEN,   "EM_BOARD layout");
static_assert(offsetof(mhfu_em_board_t, rng)   == MHFU_EM_BOARD_RNG,       "EM_BOARD layout");
static_assert(offsetof(mhfu_em_board_t, entity) == MHFU_EM_BOARD_ENTITY,   "EM_BOARD layout");
static_assert(offsetof(mhfu_em_board_t, rage)  == MHFU_EM_BOARD_RAGE,      "EM_BOARD layout");
static_assert(sizeof(mhfu_fatigue_pair_t)      == MHFU_FATIGUE_PAIR_SIZE,  "FATIGUE_PAIR layout");
static_assert(offsetof(mhfu_fatigue_pair_t, cost) == MHFU_FATIGUE_PAIR_COST, "FATIGUE_PAIR layout");
static_assert(sizeof(mhfu_fatigue_cfg_t)       == MHFU_FATIGUE_CFG_SIZE,   "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, starts) == MHFU_FATIGUE_CFG_STARTS, "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, refill) == MHFU_FATIGUE_CFG_REFILL, "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, tired_frames) == MHFU_FATIGUE_CFG_TIRED_FRAMES,
              "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, low_hp_pct) == MHFU_FATIGUE_CFG_LOW_HP_PCT,
              "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, calm) == MHFU_FATIGUE_CFG_CALM, "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, pair_count) == MHFU_FATIGUE_CFG_PAIR_COUNT,
              "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, pairs) == MHFU_FATIGUE_CFG_PAIRS, "FATIGUE_CFG layout");
static_assert(offsetof(mhfu_fatigue_cfg_t, own)   == MHFU_FATIGUE_CFG_OWN,   "FATIGUE_CFG layout");
static_assert(sizeof(mhfu_fatigue_t)           == MHFU_FATIGUE_SIZE,       "FATIGUE layout");
static_assert(offsetof(mhfu_fatigue_t, cfg)    == MHFU_FATIGUE_CFG,        "FATIGUE layout");
static_assert(offsetof(mhfu_fatigue_t, stamina) == MHFU_FATIGUE_STAMINA,   "FATIGUE layout");
static_assert(offsetof(mhfu_fatigue_t, pair)   == MHFU_FATIGUE_PAIR,       "FATIGUE layout");
static_assert(offsetof(mhfu_fatigue_t, gauge)  == MHFU_FATIGUE_GAUGE,      "FATIGUE layout");
static_assert(sizeof(mhfu_charge_up_t)         == MHFU_CHARGE_UP_SIZE,     "CHARGE_UP layout");
static_assert(offsetof(mhfu_charge_up_t, gain) == MHFU_CHARGE_UP_GAIN,     "CHARGE_UP layout");
static_assert(sizeof(mhfu_charge_pair_t)       == MHFU_CHARGE_PAIR_SIZE,   "CHARGE_PAIR layout");
static_assert(sizeof(mhfu_charge_cfg_t)        == MHFU_CHARGE_CFG_SIZE,    "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, pair_count) == MHFU_CHARGE_CFG_PAIR_COUNT,
              "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, grid) == MHFU_CHARGE_CFG_GRID, "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, chip_gauge) == MHFU_CHARGE_CFG_CHIP_GAUGE,
              "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, chip_durability) == MHFU_CHARGE_CFG_CHIP_DURABILITY,
              "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, cooldown_up) == MHFU_CHARGE_CFG_COOLDOWN_UP,
              "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, cooldown_out) == MHFU_CHARGE_CFG_COOLDOWN_OUT,
              "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, ups)   == MHFU_CHARGE_CFG_UPS,   "CHARGE_CFG layout");
static_assert(offsetof(mhfu_charge_cfg_t, pairs) == MHFU_CHARGE_CFG_PAIRS, "CHARGE_CFG layout");
static_assert(sizeof(mhfu_charge_t)            == MHFU_CHARGE_SIZE,        "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, entity)  == MHFU_CHARGE_ENTITY,      "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, asked)   == MHFU_CHARGE_ASKED,       "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, cfg)     == MHFU_CHARGE_CFG,         "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, gauge)   == MHFU_CHARGE_GAUGE,       "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, hp)      == MHFU_CHARGE_HP,          "CHARGE layout");
static_assert(offsetof(mhfu_charge_t, hits)    == MHFU_CHARGE_HITS,        "CHARGE layout");
static_assert(MHFU_CHARGE_ANSWERS == 0 && MHFU_CHARGE_ANSWERS_N == 8, "CHARGE layout");

#define CFG_CANARY_VAL 0x5645484Bu   /* 'VEHK' */

#define CUT_PAIR     0x0404u   /* em75's tail cut, EM75_REACTIONS code 11 */
#define TAIL_DROPPED 0x4000u   /* ENTITY.FLAGS' doc: TAIL_DROP ran */
#define TAIL_MESH    1u        /* the mesh TAIL_SPAWN's object draws (em75) */

/* The tail: the tip's map and the cut's wait, after the config in the block. */
typedef struct {
    uint32_t vtable;                       /* the wrapped species': its entities are posed */
    uint32_t count;                        /* pairs in force; 0 while written */
    uint8_t  pairs[MHFU_EM_TIP_MAX][2];    /* {joint, carrier} */
    uint32_t copies, waits;
    uint32_t held_ent;                     /* whose events wait for the drop */
    uint16_t held_edges;
    uint8_t  held_parts, held_broke;
} tail_t;
static_assert(sizeof(tail_t) % 4 == 0, "zeroed word by word after the config");

/* The stubs and the config live outside the PRX image: the engine parks thread
 * stacks inside it, and stubs near its top were overwritten under heavy activity.
 * They come from the user partition, and only pointers live here. */
#define RET_INSNS   4     /* jr ra; nop, padded to 16 bytes */
#define STUBS       (STUB_AI_INSNS + STUB_ACT_INSNS + STUB_EVT_INSNS + 2 * MHFU_WRAP_WORDS \
                     + STUB_QRY_INSNS + RET_INSNS)
#define BLOCK_BYTES (STUBS * 4 + MHFU_EM_BLOCK_SIZE + 128)
static_assert(CFG_SIZE + sizeof(tail_t) + sizeof(mhfu_em_board_t) + sizeof(mhfu_fatigue_t)
              + sizeof(mhfu_charge_t) == MHFU_EM_BLOCK_SIZE, "EM_BLOCK layout");
static_assert(CFG_SIZE + sizeof(tail_t) == MHFU_EM_BLOCK_BOARD, "EM_BLOCK layout");
static_assert(MHFU_EM_BLOCK_BOARD + sizeof(mhfu_em_board_t) == MHFU_EM_BLOCK_FATIGUE,
              "EM_BLOCK layout");
static_assert(MHFU_EM_BLOCK_FATIGUE + sizeof(mhfu_fatigue_t) == MHFU_EM_BLOCK_CHARGE,
              "EM_BLOCK layout");

static uint32_t *g_stub_ai;
static uint32_t *g_stub_act;
static uint32_t *g_stub_event;
static uint32_t *g_stub_brain;        /* the OBJ_VTABLE.BRAIN wrapper (wrap.h) */
static uint32_t *g_stub_gate;         /* the OBJ_VTABLE.CUT_GATE wrapper */
static uint32_t *g_stub_query;          /* the MONSTER_VTABLE.QUERY stub */
static uint32_t *g_stub_return;
static em_vhook_cfg_t *g_config;
static volatile tail_t *g_tail;
static volatile mhfu_em_board_t *g_board;   /* after the tail: the board the rules and Lua share */
static volatile mhfu_fatigue_t *g_fatigue;      /* after the board: the fatigue helper's block */
static volatile mhfu_charge_t *g_charge;       /* after the fatigue block: the charge helper's */
static volatile mhfu_em_moves_t *g_moves;   /* the own-move registry */

/* A monster's dwell and distance, which the rules gate on; one per monster the registry holds */
typedef struct {
    uint32_t entity, seen;                  /* seen: AI_TICKS at its last AI frame */
    uint32_t pair, frames;                  /* the pair its last AI frame ended in, and the frames it stood */
    uint32_t distance_squared, previous_distance_squared;   /* to its target, f32 bits */
    int16_t  look[MHFU_EM_LOOK_JOINTS];     /* what each joint of g_look is turned by, YAW units */
    uint32_t look_posed[2];                 /* the last of them as look() turned it, else 0 */
} dwell_t;
static dwell_t g_dwells[MHFU_ENTITY_REGISTRY_COUNT];
static dwell_t *g_dwell_last;               /* the last one dwell_find answered */
static mhfu_em_look_t g_look;
static volatile uint32_t g_look_joints;     /* its joint_count, 0 while off or written */
static uint32_t g_look_frames;
static uint32_t g_dwell_ran;                /* the monster of the last AI frame, whose end pair is CFG_PREV */

/* ent's entry, 0 for none; the status asks from another thread, so the cache is read once */
static dwell_t *dwell_find(uint32_t ent)
{
    if (!ent) return 0;
    dwell_t *last = g_dwell_last;
    if (last && last->entity == ent) return last;
    for (unsigned index = 0; index < MHFU_ENTITY_REGISTRY_COUNT; index++)
        if (g_dwells[index].entity == ent) return g_dwell_last = &g_dwells[index];
    return 0;
}

/* ent's entry; a monster without one takes a free one, else the one seen longest ago, afresh */
static dwell_t *dwell_of(uint32_t ent)
{
    if (dwell_t *own = dwell_find(ent)) return own;
    dwell_t *pick = &g_dwells[0];
    for (unsigned index = 1; index < MHFU_ENTITY_REGISTRY_COUNT && pick->entity; index++)
        if (!g_dwells[index].entity || g_dwells[index].seen < pick->seen) pick = &g_dwells[index];
    *pick = dwell_t{};
    pick->entity = ent;
    pick->pair = 0xFFFFFFFFu;   /* no pair yet, so its first AI frame dwells 0 */
    return g_dwell_last = pick;
}


static_assert(sizeof(mhfu_em_own_t) == MHFU_EM_OWN_SIZE, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, steer) == MHFU_EM_OWN_STEER, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, key_at) == MHFU_EM_OWN_KEY_AT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, key_count) == MHFU_EM_OWN_KEY_COUNT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, sample_at) == MHFU_EM_OWN_SAMPLE_AT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, sample_count) == MHFU_EM_OWN_SAMPLE_COUNT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, turn_at) == MHFU_EM_OWN_TURN_AT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, turn_count) == MHFU_EM_OWN_TURN_COUNT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, stuck_main) == MHFU_EM_OWN_STUCK_MAIN, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, next.after) == MHFU_EM_OWN_AFTER, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, next.hand) == MHFU_EM_OWN_HAND, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, settles) == MHFU_EM_OWN_SETTLES, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, lunge_at) == MHFU_EM_OWN_LUNGE_AT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, along) == MHFU_EM_OWN_ALONG, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, extra_at) == MHFU_EM_OWN_EXTRA_AT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, extra_count) == MHFU_EM_OWN_EXTRA_COUNT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, speed_count) == MHFU_EM_OWN_SPEED_COUNT, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, speeds) == MHFU_EM_OWN_SPEEDS, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, slides) == MHFU_EM_OWN_SLIDES, "EM_OWN layout");
static_assert(offsetof(mhfu_em_own_t, valid) == MHFU_EM_OWN_VALID, "EM_OWN layout");
static_assert(sizeof(mhfu_em_moves_t) == MHFU_EM_MOVES_SIZE, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, req_ent) == MHFU_EM_MOVES_REQ_ENT, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, tag_slot) == MHFU_EM_MOVES_TAG_SLOT, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, key_top) == MHFU_EM_MOVES_KEY_TOP, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, sample_top) == MHFU_EM_MOVES_SAMPLE_TOP, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, lunge_top) == MHFU_EM_MOVES_LUNGE_TOP, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, turn_top) == MHFU_EM_MOVES_TURN_TOP, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, extra_top) == MHFU_EM_MOVES_EXTRA_TOP, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, tag_then) == MHFU_EM_MOVES_TAG_THEN, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, combos) == MHFU_EM_MOVES_COMBOS, "EM_MOVES layout");
static_assert(sizeof(mhfu_em_combo_t) == MHFU_EM_COMBO_SIZE, "EM_COMBO layout");
static_assert(offsetof(mhfu_em_combo_t, then) == MHFU_EM_COMBO_THEN, "EM_COMBO layout");
static_assert(sizeof(mhfu_em_then_t) == MHFU_EM_THEN_SIZE, "EM_THEN layout");
static_assert(offsetof(mhfu_em_then_t, right) == MHFU_EM_THEN_RIGHT, "EM_THEN layout");
static_assert(offsetof(mhfu_em_then_t, ahead) == MHFU_EM_THEN_AHEAD, "EM_THEN layout");
static_assert(offsetof(mhfu_em_then_t, within) == MHFU_EM_THEN_WITHIN, "EM_THEN layout");
static_assert(MHFU_EM_COMBOS <= 0x100 && MHFU_EM_MOVES <= MHFU_EM_COMBO_ID,
              "an enter's sub is a byte, and combos are the ids past every slot");
static_assert(offsetof(mhfu_em_moves_t, req_force) == MHFU_EM_MOVES_REQ_FORCE, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, moves) == MHFU_EM_MOVES_MOVES, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, keys) == MHFU_EM_MOVES_KEYS, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, samples) == MHFU_EM_MOVES_SAMPLES, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, lunges) == MHFU_EM_MOVES_LUNGES, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, turns) == MHFU_EM_MOVES_TURNS, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, extras) == MHFU_EM_MOVES_EXTRAS, "EM_MOVES layout");
static_assert(offsetof(mhfu_em_moves_t, scratch) == MHFU_EM_MOVES_SCRATCH, "EM_MOVES layout");
/* the act stub reaches them by 16-bit offsets from the registry and from a slot */
static_assert(MHFU_EM_MOVES_REQ_FORCE < 0x8000 && MHFU_EM_MOVES_MOVES + MHFU_EM_OWN_VALID < 0x8000,
              "EM_MOVES offsets past a 16-bit immediate");
/* a slot's pool indices are 16 bits, its lunge's and its extra turns' 8 */
static_assert(MHFU_EM_KEYS <= 0xFFFF && MHFU_EM_SAMPLES <= 0xFFFF && MHFU_EM_TURNS <= 0xFFFF
              && MHFU_EM_LUNGES < 0xFF && MHFU_EM_EXTRAS <= 0xFF, "EM_MOVES pools past an index");
static_assert(MHFU_OWN_MOVES < 0xFF, "EM_MOVES slots past a byte, 0xFF being none");

static void cfg_reset_live(void)
{
    /* everything the stubs derive from the running monster; (0,0) packs to 0, so
     * a zeroed history would read as two ticks in (0,0) and fire the one-shot */
    g_config->prev_pair = g_config->prev2_pair = 0xFFFFFFFFu;
    for (unsigned index = 0; index < MHFU_ENTITY_REGISTRY_COUNT; index++) g_dwells[index] = dwell_t{};
    g_dwell_last = 0;
    g_dwell_ran = 0;
    g_config->sub_pending = g_config->sub_to_pending = 0;
    g_config->skip = 0;
    g_config->mute_ent = 0;
}

static void place_block(uint8_t *base)
{
    base = (uint8_t *)(((uintptr_t)base + 63) & ~(uintptr_t)63);
    g_stub_ai  = (uint32_t *)base;
    g_stub_act = (uint32_t *)(base + STUB_AI_INSNS * 4);
    g_stub_event = (uint32_t *)(base + (STUB_AI_INSNS + STUB_ACT_INSNS) * 4);
    g_stub_brain = (uint32_t *)(base + (STUB_AI_INSNS + STUB_ACT_INSNS + STUB_EVT_INSNS) * 4);
    g_stub_gate = (uint32_t *)(base + (STUB_AI_INSNS + STUB_ACT_INSNS + STUB_EVT_INSNS
                                       + MHFU_WRAP_WORDS) * 4);
    g_stub_query = (uint32_t *)(base + (STUBS - RET_INSNS - STUB_QRY_INSNS) * 4);
    g_stub_return = (uint32_t *)(base + (STUBS - RET_INSNS) * 4);
    g_config     = (em_vhook_cfg_t *)(base + STUBS * 4);
    g_tail          = (volatile tail_t *)(base + STUBS * 4 + CFG_SIZE);
    g_board    = (volatile mhfu_em_board_t *)(base + STUBS * 4 + CFG_SIZE + sizeof(tail_t));
    g_fatigue      = (volatile mhfu_fatigue_t *)(base + STUBS * 4 + CFG_SIZE + sizeof(tail_t)
                                             + sizeof(mhfu_em_board_t));
    g_charge      = (volatile mhfu_charge_t *)(base + STUBS * 4 + MHFU_EM_BLOCK_CHARGE);
    for (unsigned word = 0; word < MHFU_EM_BLOCK_SIZE / 4; word++) ((uint32_t *)g_config)[word] = 0;
    cfg_reset_live();
}

static void no_combos(void)
{
    for (unsigned combo = 0; combo < MHFU_EM_COMBOS; combo++) g_moves->combos[combo].then.slot = MHFU_EM_NO_MOVE;
    g_moves->tag_then.slot = MHFU_EM_NO_MOVE;
}

static void place_moves(void *address)
{
    g_moves = (volatile mhfu_em_moves_t *)(((uintptr_t)address + 63) & ~(uintptr_t)63);
    volatile uint32_t *words = (volatile uint32_t *)g_moves;
    for (unsigned word = 0; word < sizeof(mhfu_em_moves_t) / 4; word++) words[word] = 0;
    g_moves->tag_slot = MHFU_EM_NO_MOVE;
    no_combos();
    g_moves->magic = MHFU_EM_MOVES_CANARY;
}

#ifndef MHFU_HOST
static int g_block = -1;

/* Low, not High: High lands in PPSSPP's extra-RAM window, and a stub there exits the emulator
 * once its store retargets into normal RAM. NULL on failure, logged. */
static void *alloc_low(const char *name, unsigned bytes, int *uid)
{
    *uid = sceKernelAllocPartitionMemory(2, name, PSP_SMEM_Low, bytes, 0);
    if (*uid < 0) {
        mhfu_log("[%s] partition alloc of %s FAILED (%d) - refusing", OWNER, name, *uid);
        return 0;
    }
    void *base = sceKernelGetBlockHeadAddr(*uid);
    if ((uintptr_t)base >= MHFU_USER_RAM_END) {
        mhfu_log("[%s] %s at 0x%08X is in the extra-RAM window - refusing", OWNER, name,
                 (unsigned)(uintptr_t)base);
        sceKernelFreePartitionMemory(*uid);
        *uid = -1;
        return 0;
    }
    return base;
}

static int alloc_block(void)
{
    if (g_block >= 0) return 0;
    uint8_t *base = (uint8_t *)alloc_low("em_vhook", BLOCK_BYTES, &g_block);
    if (!base) return -1;
    place_block(base);
    mhfu_log("[%s] block @0x%08X (outside the PRX image), cfg @0x%08X, %u bytes for %d rules",
             OWNER, (unsigned)(uintptr_t)g_stub_ai, (unsigned)(uintptr_t)g_config,
             (unsigned)BLOCK_BYTES, MHFU_EM_RULES);
    return 0;
}

static int alloc_moves(void)
{
    int uid;
    void *address = alloc_low("em_moves", sizeof(mhfu_em_moves_t) + 64, &uid);
    if (!address) return -1;
    place_moves(address);
    mhfu_log("[%s] own moves @0x%08X, %u bytes for %d moves", OWNER, (unsigned)(uintptr_t)g_moves,
             (unsigned)(sizeof(mhfu_em_moves_t) + 64), MHFU_EM_MOVES);
    return 0;
}
#endif

#ifndef MHFU_HOST
static uint32_t g_vtable;            /* the species vtable we latched onto */
static uint32_t g_original_gate;         /* the species' own CUT_GATE */
static uint32_t g_original_query;          /* the species' own QUERY */
#endif
static int      g_installed;
static int      g_query_wrapped;       /* MONSTER_VTABLE.QUERY carries the charge stub */

/* --- the brain: slot 29 calls it every AI frame, before the C step. ----
 *
 * It enters the pair mhfu_em_request asked for, keeps the pair's dwell, the target's distance and
 * the monster events, then plays or enters at most one thing: an own move asked for
 * (mhfu_em_play), else the move of the rule on the flinch whose reaction the last host step
 * replaced, else the AFTER of the registry's move that just ended on its clip, its length, its
 * stop or a wall, else the first rule that holds. Last, the rules on the
 * flinch arm the reaction replacement for the host step that follows. An own move goes to the
 * move player here, and its step, called right after, enters the carrier the same AI frame. While
 * the tail cut waits for its drop it enters and plays nothing (cut_waits). Runs inside the
 * engine's AI step: it never logs. */

#ifndef MHFU_HOST
static void enter(uint32_t ent, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    mhfu_call(MHFU_ENTER_ACTION, ent, main_state, sub_state, mode);
}
#else
extern "C" void mhfu_host_enter(uint32_t ent, uint32_t main_state, uint32_t sub_state, uint32_t mode);
static void enter(uint32_t ent, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    mhfu_host_enter(ent, main_state, sub_state, mode);
}
#endif

/* the species' own tail-cut gate on ent */
#ifndef MHFU_HOST
static uint32_t gate_orig(uint32_t ent) { return mhfu_call(g_original_gate, ent); }
#else
extern "C" uint32_t mhfu_host_gate(uint32_t ent);
static uint32_t gate_orig(uint32_t ent) { return mhfu_host_gate(ent); }
#endif

static void copy_words(volatile void *dest, const volatile void *from, unsigned bytes)
{
    volatile uint32_t *dest_words = (volatile uint32_t *)dest;
    const volatile uint32_t *source_words = (const volatile uint32_t *)from;
    for (unsigned word = 0; word < bytes / 4; word++) dest_words[word] = source_words[word];
}

static uint32_t pair_of(uint32_t ent)
{
    return ((uint32_t)mhfu_mem_read_u8(ent + MHFU_ENTITY_MAIN_STATE) << 8)
         | mhfu_mem_read_u8(ent + MHFU_ENTITY_SUB_STATE);
}

static uint32_t f32_bits(float value) { union { float value; uint32_t bits; } converter; converter.value = value; return converter.bits; }
static float bits_f32(uint32_t bits) { union { float value; uint32_t bits; } converter; converter.bits = bits; return converter.value; }

/* the move player runs a move, or one waits for its step */
static int busy(const volatile mhfu_move_state_t *move_state)
{
    return move_state->pending || move_state->state == MHFU_MOVE_ENTERING || move_state->state == MHFU_MOVE_PLAYING;
}

/* the slot the move player's current or last move came from, or -1 */
static int ours(const volatile mhfu_move_state_t *move_state)
{
    if (!g_moves || g_moves->tag_slot == MHFU_EM_NO_MOVE || move_state->started != g_moves->tag_started) return -1;
    return (int)g_moves->tag_slot;
}

/* slot's steering in the registry's scratch, with what it holds in the pools */
static const volatile mhfu_steer_spec_t *steer_of(const volatile mhfu_em_own_t *own_move)
{
    volatile mhfu_steer_spec_t *steer_spec = &g_moves->scratch;
    copy_words(&steer_spec->steer, &own_move->steer, sizeof(mhfu_steer_t));
    steer_spec->key_count = own_move->key_count;
    steer_spec->stuck_main = own_move->stuck_main;
    steer_spec->stuck_sub = own_move->stuck_sub;
    steer_spec->stuck_mode = own_move->stuck_mode;
    for (unsigned index = 0; index < own_move->key_count && index < MHFU_STEER_KEYS; index++)
        steer_spec->keys[index] = g_moves->keys[own_move->key_at + index];
    unsigned count = own_move->sample_count < MHFU_STEER_SAMPLES ? own_move->sample_count : MHFU_STEER_SAMPLES;
    steer_spec->sample_count = (uint16_t)count;
    if (count) copy_words(steer_spec->samples, &g_moves->samples[own_move->sample_at], count * sizeof(mhfu_travel_sample_t));
    count = own_move->turn_count < MHFU_STEER_TURNS ? own_move->turn_count : MHFU_STEER_TURNS;
    steer_spec->turn_count = (uint16_t)count;
    for (unsigned index = 0; index < count; index++) steer_spec->turns[index] = g_moves->turns[own_move->turn_at + index];
    steer_spec->lunge.hi = 0;
    if (own_move->lunge_at != MHFU_EM_NO_LUNGE)
        copy_words(&steer_spec->lunge, &g_moves->lunges[own_move->lunge_at], sizeof(mhfu_steer_lunge_t));
    steer_spec->along = own_move->along;
    steer_spec->settles = own_move->settles;
    count = own_move->extra_count < MHFU_STEER_EXTRAS ? own_move->extra_count : MHFU_STEER_EXTRAS;
    steer_spec->extra_count = (uint8_t)count;
    if (count) copy_words(steer_spec->extras, &g_moves->extras[own_move->extra_at], count * sizeof(mhfu_steer_t));
    steer_spec->speed_count = own_move->speed_count;
    copy_words(steer_spec->speeds, own_move->speeds, sizeof(own_move->speeds));
    copy_words(steer_spec->slides, own_move->slides, sizeof(own_move->slides));
    return steer_spec;
}

static void fat_own(uint32_t ent, uint32_t slot);
static void chg_own(uint32_t ent, uint32_t slot);

/* the move player's next move is slot's, on ent: what ours() reads */
static void tag(uint32_t ent, uint32_t slot, const volatile mhfu_move_state_t *move_state)
{
    g_moves->tag_slot = slot;
    g_moves->tag_started = move_state->started + 1;   /* the step starts it right after us */
    g_moves->tag_then.slot = MHFU_EM_NO_MOVE;   /* a combo's first sets it after this */
    g_moves->plays++;
    fat_own(ent, slot);
    chg_own(ent, slot);
}

/* slot's move into mv and its steering (in the registry's scratch) into *steer, forced or not: how
 * a slot goes to the move player, asked (play_slot) or told (mhfu_em_chain). 0 for an empty slot. */
static int fill(uint32_t slot, int force, mhfu_move_t *move, const mhfu_steer_spec_t **steer)
{
    if (slot >= MHFU_EM_MOVES || !g_moves->moves[slot].valid) return 0;
    const volatile mhfu_em_own_t *own_move = &g_moves->moves[slot];
    copy_words(move, &own_move->move, sizeof(*move));
    move->force = (uint8_t)(force != 0);
    *steer = (const mhfu_steer_spec_t *)steer_of(own_move);
    return 1;
}

/* A move that is followed ends into its carrier with the AI script's wake cleared, so the host
 * brain does not cut in before the move after it. The carrier again at the end, so a successor
 * on another carrier follows; the hub it enters wakes the AI script, so the move player clears
 * that wake. */
static void follow(mhfu_move_t *move)
{
    move->hold_script = 1;
    if (move->back_main == MHFU_MOVE_NO_PAIR) {
        move->back_main = move->carrier_main;
        move->back_sub = move->carrier_sub;
        move->back_mode = 0;
    }
}

static mhfu_em_then_t get(const volatile mhfu_em_then_t *then)
{
    return {then->slot, then->right, then->ahead, then->within};
}

static void put(volatile mhfu_em_then_t *then, mhfu_em_then_t value)
{
    then->slot = value.slot;
    then->right = value.right;
    then->ahead = value.ahead;
    then->within = value.within;
}

/* Plays slot on ent, forced or not; it is the first move of `combo`, if one is given. */
static int play_slot(uint32_t ent, uint32_t slot, const volatile mhfu_move_state_t *move_state, int force,
                     const volatile mhfu_em_combo_t *combo = 0)
{
    mhfu_move_t move;
    const mhfu_steer_spec_t *steer_spec;
    if (!fill(slot, force, &move, &steer_spec)) return 0;
    if (combo) follow(&move);
    mhfu_move_steer(steer_spec);
    if (!mhfu_move_play(ent, &move)) return 0;
    tag(ent, slot, move_state);
    if (combo) put(&g_moves->tag_then, get(&combo->then));
    return 1;
}

/* slot is in the registry and holds a move */
static bool holds(uint32_t slot) { return slot < MHFU_EM_MOVES && g_moves->moves[slot].valid; }

/* slot holds a move, or names none */
__attribute__((noinline)) static bool begins(uint32_t slot) { return slot == MHFU_EM_NO_MOVE || holds(slot); }

/* every slot `then` may play holds a move, and it names one */
static bool plays(const volatile mhfu_em_then_t *then)
{
    return holds(then->slot) && begins(then->right) && begins(then->ahead);
}

/* the combo a request's id names, registered and its moves there, else 0 */
static const volatile mhfu_em_combo_t *combo_of(uint32_t id)
{
    if (id < MHFU_EM_COMBO_ID || id >= MHFU_EM_COMBO_ID + MHFU_EM_COMBOS) return 0;
    const volatile mhfu_em_combo_t *combo = &g_moves->combos[id - MHFU_EM_COMBO_ID];
    return begins(combo->first) && plays(&combo->then) ? combo : 0;
}

/* the slot of `then` that plays, by where the target is; none where its own names none */
__attribute__((noinline)) static uint32_t choose(const volatile mhfu_em_then_t *then, uint32_t ent)
{
    const uint32_t slot = then->slot, ahead = then->ahead, right = then->right;
    if (slot == MHFU_EM_NO_MOVE) return slot;
    const int32_t angle = mhfu_move_angle(ent), within = then->within * (MHFU_STEER_TURN / 256);
    if (ahead != MHFU_EM_NO_MOVE && angle >= -within && angle < within) return ahead;
    return right != MHFU_EM_NO_MOVE && angle < 0 ? right : slot;
}

/* what a request names: a slot, or a combo's first move with its THEN to follow, its THEN at once
 * without one */
static int play_request(uint32_t ent, uint32_t id, const volatile mhfu_move_state_t *move_state, int force)
{
    const volatile mhfu_em_combo_t *combo = combo_of(id);
    uint32_t slot = combo ? combo->first : id;
    if (combo && slot == MHFU_EM_NO_MOVE) {
        slot = choose(&combo->then, ent);
        combo = 0;
    }
    return play_slot(ent, slot, move_state, force, combo);
}

/* slot's move names its own successor, and did not end its pair early */
static bool goes_on(int slot)
{
    return g_moves->moves[slot].next.after.slot != MHFU_EM_NO_MOVE && !mhfu_move_state()->over;
}

/* The slot that plays when slot k's move ends on ent: its AFTER, else the THEN of the combo whose
 * chain it ends, by where the target is; MHFU_EM_NO_MOVE for none. The one place a successor is
 * chosen. */
static uint32_t successor(int slot, uint32_t ent)
{
    return choose(goes_on(slot) ? &g_moves->moves[slot].next.after : &g_moves->tag_then, ent);
}

/* The successor's blend after slot's move, by the angle to the target (EM_OWN.HAND), and what it
 * does in each AI frame of it. Without a table the successor's own blend, in which one that settles
 * goes on as slot's move did. */
static mhfu_steer_settle_t hand_over(int slot, uint32_t ent, mhfu_move_t *move, const mhfu_steer_spec_t *steer)
{
    const volatile uint8_t *hand = g_moves->moves[slot].next.hand;
    mhfu_steer_settle_t settle = {0, {0, 0}};
    uint32_t any = 0;
    for (unsigned index = 0; index < MHFU_EM_OWN_HAND_COUNT; index++) any |= hand[index];
    if (!any) {
        const volatile mhfu_steer_settle_t *held = &mhfu_move_state()->steer.settle;
        if (steer->settles) settle = {held->turn, {held->slide.x, held->slide.z}};
        return settle;
    }
    const int32_t angle = mhfu_move_angle(ent), size = angle < 0 ? -angle : angle;
    const uint32_t step = (uint32_t)size * (2 * MHFU_EM_OWN_HAND_COUNT) / (MHFU_STEER_TURN / 2);
    const uint32_t index = step < 2 * MHFU_EM_OWN_HAND_COUNT ? step : 2 * MHFU_EM_OWN_HAND_COUNT - 1;
    const uint32_t share = (uint32_t)(hand[index / 2] >> (4 * (index & 1))) & 0xF;
    const uint32_t percent = mhfu_steer_speed(steer, move->start);
    const uint32_t frames = ((share + 1) * 200 + percent) / (2 * percent);
    const int32_t stands = frames > MHFU_BLEND_MOST ? MHFU_BLEND_MOST : frames > 1 ? (int32_t)frames - 1 : 0;
    move->blend = MHFU_BLEND_FRAMES(move->blend < 0 ? -stands : stands);
    if (!steer->settles) return settle;
    if (share >= steer->settles) settle.turn = (int16_t)(angle / (int32_t)share);
    for (unsigned side = 0; side < MHFU_STEER_SLIDES; side++)
        if (steer->slides[side].from && size >= steer->slides[side].from) settle.slide = steer->slides[side].step;
    return settle;
}

/* The move that just ended on its clip's end into its carrier or on a wall names a successor, which
 * plays this frame: that move's slot, else -1. */
static int chain_due(uint32_t ent, const volatile mhfu_move_state_t *move_state)
{
    const int slot = ours(move_state);
    if (slot < 0 || move_state->state != MHFU_MOVE_DONE || move_state->entity != ent
        || !(move_state->end == MHFU_MOVE_END_BACK || move_state->end == MHFU_MOVE_END_WALL)
        || successor(slot, ent) == MHFU_EM_NO_MOVE)
        return -1;
    return slot;
}

/* A walk that follows itself and got less far than this in one round is held off: it is over. */
static const float GETS_ON = 50.0f;

/* slot's move goes on with the walk of the one before it */
static bool walks_on(uint32_t slot)
{
    return (g_moves->moves[slot].move.near_how & MHFU_MOVE_NEAR_WALKS) == MHFU_MOVE_NEAR_WALKS;
}

/* The move player's step ended and asks for the successor in place, on its carrier: the playing
 * slot's, taken and tagged as a play, or 0 (the old way: the carrier, then chain_due). A successor
 * on another carrier, or a move that enters a back pair of its own, is left to that way. */
extern "C" int mhfu_em_chain(uint32_t ent, int walked, mhfu_move_t *move,
                             const mhfu_steer_spec_t **steer, mhfu_steer_settle_t *settle)
{
    const volatile mhfu_move_state_t *move_state = mhfu_move_state();
    const int playing_slot = g_moves && move_state ? ours(move_state) : -1;
    if (playing_slot < 0 || move_state->state != MHFU_MOVE_PLAYING || move_state->entity != ent) return 0;
    int last = playing_slot;
    uint32_t slot = successor(last, ent);
    if (slot == (uint32_t)last && move_state->from[3] - move_state->from[2] < GETS_ON) walked = 1;
    while (walked && holds(slot) && walks_on(slot)) {
        if (slot == (uint32_t)last || g_moves->moves[slot].move.near_how & MHFU_MOVE_NEAR_OVER) return -1;
        last = (int)slot;
        slot = successor(last, ent);
    }
    if (!holds(slot)) return last == playing_slot ? 0 : -1;
    const volatile mhfu_move_t *next_move = &g_moves->moves[slot].move, *was = &move_state->move;
    if (next_move->carrier_main != was->carrier_main || next_move->carrier_sub != was->carrier_sub
        || was->back_main != was->carrier_main || was->back_sub != was->carrier_sub)
        return 0;
    if (!fill(slot, was->force, move, steer)) return 0;
    *settle = hand_over(last, ent, move, *steer);
    const mhfu_em_then_t then = get(&g_moves->tag_then);
    const bool waits = then.slot != MHFU_EM_NO_MOVE && goes_on(last);
    tag(ent, slot, move_state);
    if (waits) {   /* still the first's chain: THEN waits */
        put(&g_moves->tag_then, then);
        follow(move);
    }
    g_moves->chained++;
    return 1;
}

/* rule r's pair or own move, dwell, distance and cooldown hold on ent this frame */
static int gates(const cfg_rule_t *rule, uint32_t ent, const volatile mhfu_move_state_t *move_state)
{
    const dwell_t *own = dwell_of(ent);
    uint32_t dwell = own->frames;
    if (rule->from_move) {
        if (ours(move_state) != rule->from_move - 1 || move_state->state != MHFU_MOVE_PLAYING || move_state->entity != ent)
            return 0;
        dwell = move_state->frames;
    } else if (rule->from_mask) {
        uint32_t pair = pair_of(ent);
        if (busy(move_state) || !((rule->from_mask >> (pair >> 8)) & 1)) return 0;
        if (rule->from_sub != MHFU_EM_SUB_ANY && rule->from_sub != (pair & 0xFF)) return 0;
    }
    /* distances squared as f32 bits: non-negative floats order like unsigned ints */
    uint32_t distance_squared = own->distance_squared, prev = own->previous_distance_squared;
    if (dwell < rule->min_frames || distance_squared < rule->min_distance_squared || distance_squared >= rule->max_distance_squared) return 0;
    if ((rule->flags & MHFU_EM_RULE_RECEDING) && !(prev < distance_squared)) return 0;
    if ((rule->flags & MHFU_EM_RULE_CLOSING) && !(distance_squared < prev)) return 0;
    return g_config->ai_ticks - rule->last_fire >= rule->cooldown;
}

/* --- the board: counters and signals the rules and Lua share for the monster ---------------- */

static int16_t sat16(int32_t value) { return (int16_t)(value > 32767 ? 32767 : value < -32768 ? -32768 : value); }

static uint32_t rng_next(void)   /* xorshift32; the state is never 0 */
{
    uint32_t state = g_board->rng;
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    g_board->rng = state;
    return state;
}

/* --- rage: the engine's own levers, written from the brain's thread ---------------------------- */

#define NO_ANGER 32767   /* an ANGER_THRESHOLD no hit reaches */

static uint8_t  g_natural = 1;    /* mhfu_em_natural_rage: the species' anger starts rage */
static uint8_t  g_threshold_pending;    /* the board's monster is due its threshold */
static uint32_t g_threshold_entity;        /* the monster whose threshold we raised, 0 none ... */
static uint16_t g_threshold_saved;      /* ... and the species' value there */
static int32_t  g_gate_percent;       /* mhfu_em_sever_gate: the cut only below this HP percent, 0 any, -1 none */
static uint32_t g_gate_refused;

/* the defaults: natural rage on, any cut, nothing raised */
static void rage_reset(void)
{
    g_natural = 1;
    g_threshold_pending = 0;
    g_threshold_entity = 0;
    g_gate_percent = 0;
    g_gate_refused = 0;
}

/* The start is pending: the engine's MONSTER_STEP runs RAGE_START in its next frame. Set while
 * the monster is enraged it would restart the timer and roar again. */
static void enrage(uint32_t ent)
{
    const uint32_t flags = mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS);
    if (!(flags & MHFU_MONSTER_FLAG_ENRAGED))
        mhfu_mem_write_u32(ent + MHFU_ENTITY_FLAGS, flags | MHFU_MONSTER_FLAG_RAGE_START);
}

/* One frame of rage left: RAGE_END runs in the next. The flag alone would leave the values. */
static void calm(uint32_t ent)
{
    if (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & MHFU_MONSTER_FLAG_ENRAGED)
        mhfu_mem_write_u16(ent + MHFU_ENTITY_RAGE_TIMER, 1);
}

/* ent's anger threshold as mhfu_em_natural_rage has it: raised once, the species' value kept for
 * the restore. Not maintained: whatever the engine writes later stands. */
static void threshold_sync(uint32_t ent)
{
    const uint32_t address = ent + MHFU_ENTITY_ANGER_THRESHOLD;
    if (g_natural) {
        if (g_threshold_entity == ent) {
            mhfu_mem_write_u16(address, g_threshold_saved);
            g_threshold_entity = 0;
        }
        return;
    }
    if (g_threshold_entity != ent) {
        g_threshold_saved = mhfu_mem_read_u16(address);
        g_threshold_entity = ent;
    }
    mhfu_mem_write_u16(address, NO_ANGER);
}

/* --- the tail cut's gate: REACTION_CHECK asks vt[CUT_GATE](entity) when the cut counter runs out,
 * and a 0 puts the counter back. The wrapper (wrap_gate) calls this in the gate's place. */

/* no cut at or above g_gate_percent of the HP, or none, for a monster of the species vtable the
 * brain serves */
static int gate_refuses(uint32_t ent)
{
    if (!g_gate_percent || mhfu_mem_read_u32(ent + MHFU_ENTITY_VTABLE) != g_tail->vtable) return 0;
    if (g_gate_percent < 0) return 1;
    const int32_t max = mhfu_mem_read_u16(ent + MHFU_ENTITY_MAX_HP);
    return max && (int32_t)mhfu_mem_read_u16(ent + MHFU_ENTITY_HP) * 100 >= g_gate_percent * max;
}

/* the species' gate has refusals of its own, so it runs on every cut the percent allows */
static uint32_t gate_call(uint32_t ent)
{
    if (gate_refuses(ent)) {
        g_gate_refused++;
        return 0;
    }
    return gate_orig(ent);
}

/* --- fatigue: a stamina for the board's monster, shown as gauge A (mhfu/fatigue.h) ------------- */

static int enraged_now(uint32_t ent)
{
    return (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & MHFU_MONSTER_FLAG_ENRAGED) != 0;
}

static int fat_low_hp_now(uint32_t ent)
{
    return fat_low_hp(mhfu_mem_read_u16(ent + MHFU_ENTITY_HP),
                      mhfu_mem_read_u16(ent + MHFU_ENTITY_MAX_HP), g_fatigue->cfg.low_hp_pct);
}

/* The species' own anger starts no rage while the monster is tired and CFG.CALM asks; the
 * setting Lua made is given back after, and is left alone when it was already off. */
static void fat_rage(void)
{
    fat_t *fatigue = g_fatigue;
    const int want = fatigue->tired && fatigue->cfg.calm;
    if (want && !fatigue->held && g_natural) {
        g_natural = 0;
        g_threshold_pending = 1;
        fatigue->held = 1;
    } else if (!want && fatigue->held) {
        g_natural = 1;
        g_threshold_pending = 1;
        fatigue->held = 0;
    }
}

/* A tired spell starts at 0 stamina; gauge A follows the state, written only when it differs. */
static void fat_settle_now(uint32_t ent, int enraged)
{
    fat_t *fatigue = g_fatigue;
    fat_settle(fatigue, enraged);
    fat_rage();
    const int32_t gmax = (int32_t)mhfu_mem_read_u32(ent + MHFU_ENTITY_GAUGE_A_MAX);
    if (gmax <= 0) return;
    const int32_t want = fat_gauge(fatigue->cfg.max, fatigue->stamina, (int)fatigue->tired, gmax);
    if ((int32_t)mhfu_mem_read_u32(ent + MHFU_ENTITY_GAUGE_A) != want)
        mhfu_mem_write_u32(ent + MHFU_ENTITY_GAUGE_A, (uint32_t)want);
    fatigue->gauge = want;
}

/* Each AI frame of the board's monster: the start, the cost of a pair entered, the tired spell. */
static void fat_frame(uint32_t ent, uint32_t pair)
{
    fat_t *fatigue = g_fatigue;
    if (!fatigue->enabled || ent != g_board->entity) return;
    const int enraged = enraged_now(ent);
    if (!fatigue->seen) {
        fat_start(fatigue, rng_next() >> 8, pair);
    } else if (pair != fatigue->pair) {
        fatigue->pair = pair;
        if (!enraged) fat_charge(fatigue, fat_pair_cost(&fatigue->cfg, pair >> 8, pair & 0xFF),
                                 fat_low_hp_now(ent));
    }
    fat_tick(fatigue);
    fat_settle_now(ent, enraged);
}

/* The move player took own move `slot` on ent: its cost. */
static void fat_own(uint32_t ent, uint32_t slot)
{
    fat_t *fatigue = g_fatigue;
    if (!fatigue->enabled || !fatigue->seen || ent != g_board->entity) return;
    const int enraged = enraged_now(ent);
    if (!enraged) fat_charge(fatigue, fat_own_cost(&fatigue->cfg, slot), fat_low_hp_now(ent));
    fat_settle_now(ent, enraged);
}

/* A new monster, or none: nothing seen, and the species' anger given back. */
static void fat_forget(void)
{
    fat_t *fatigue = g_fatigue;
    if (fatigue->held) {
        g_natural = 1;
        g_threshold_pending = 1;
    }
    fat_reset(fatigue);
}

static void fat_off(void)
{
    g_fatigue->enabled = 0;
    fat_forget();
}

/* --- charge: a gauge, a charged state and a cooldown for the board's monster, answered through
 * the species' query slot (mhfu/charge.h) ------------------------------------------------------ */

/* A new monster, or none: nothing seen, and the query stub answers for nobody. */
static void chg_forget(void) { chg_reset(g_charge); }

static void chg_off(void)
{
    g_charge->enabled = 0;
    chg_forget();
}

/* Each AI frame of the board's monster: the baseline, the cooldown, the hits, a discharge, and the
 * transform once the gauge is full and the move player has nothing of ours to finish. */
static void chg_frame(uint32_t ent, uint32_t pair, const volatile mhfu_move_state_t *move_state)
{
    chg_t *charge = g_charge;
    if (!charge->enabled || ent != g_board->entity) return;
    const uint32_t health = mhfu_mem_read_u16(ent + MHFU_ENTITY_HP);
    if (!charge->seen) {
        chg_start(charge, ent, health);
    } else {
        chg_tick(charge);
        if (health < charge->hp) chg_hit(charge);
        charge->hp = health;
        chg_settle(charge, pair);
        const uint32_t now = g_config->ai_ticks;
        if (chg_wants_transform(charge) && health && !busy(move_state) && chain_due(ent, move_state) < 0 && !g_moves->req_ent
            && !chg_pair_discharges(&charge->cfg, pair)
            && (!charge->xform_at || now - charge->xform_at >= MHFU_CHARGE_ASK_GAP)
            && mhfu_em_play(ent, charge->cfg.transform, 1))
            charge->xform_at = now;
    }
    chg_answers(charge);
}

/* The move player took own move `slot` on ent: the transform's start charges, a charge-up's
 * raises the gauge. */
static void chg_own(uint32_t ent, uint32_t slot)
{
    chg_t *charge = g_charge;
    if (!charge->enabled || !charge->seen || ent != g_board->entity) return;
    if (!chg_transform_start(charge, slot))
        chg_up_start(charge, slot, mhfu_mem_read_u16(ent + MHFU_ENTITY_HP),
                     mhfu_mem_read_u16(ent + MHFU_ENTITY_MAX_HP));
    chg_answers(charge);
}

/* ent's board: counters, signals and parts 0, the generator reseeded; ent 0 for none yet. The
 * monster is due its anger threshold. */
static void board_reset(uint32_t ent)
{
    fat_forget();
    chg_forget();
    volatile uint32_t *words = (volatile uint32_t *)g_board;
    for (unsigned index = 0; index < sizeof(mhfu_em_board_t) / 4; index++) words[index] = 0;
    g_threshold_entity = 0;
    g_threshold_pending = 1;
    g_board->entity = ent;
    g_board->rng = ((ent * 0x9E3779B1u) ^ mhfu_usec()) | 1u;
    for (int index = 0; index < 4; index++) rng_next();   /* a near seed gives a near first draw */
}

/* the signals raised since the last take, as a mask by index; cleared as taken */
static uint16_t take_signals(void)
{
    uint16_t mask = 0;
    for (unsigned index = 0; index < MHFU_EM_SIGNALS; index++) {
        if (!g_board->signals[index]) continue;
        g_board->signals[index] = 0;
        mask = (uint16_t)(mask | (1u << index));
    }
    return mask;
}

/* the rage Lua queued (mhfu_em_rage), as the effect */
static void take_rage(uint32_t ent)
{
    const uint8_t rage = g_board->rage;
    if (!rage) return;
    g_board->rage = MHFU_EM_RAGE_NONE;
    if (rage == MHFU_EM_RAGE_ON) enrage(ent);
    else calm(ent);
}

/* --- the conditions --------------------------------------------------------------------------- */

#define SIDE_FRONT  1u   /* mhfu_em_op_t.arg of side */
#define SIDE_LEFT   2u   /* the monster's own */
#define SIDE_RIGHT  4u
#define SIDE_BEHIND 8u
#define SIDES       (SIDE_FRONT | SIDE_LEFT | SIDE_RIGHT | SIDE_BEHIND)

/* ENTITY.ROTATION's rows (4 floats each) are the images of the monster's axes, rebuilt from YAW
 * every frame: row 2 faces forward (YAW is atan2 of its x over its z, as Entity.facing reads it)
 * and row 0 is its left, the side YAW grows toward. A float index each, x then z two on. */
#define ROW_FORWARD 8
#define ROW_LEFT    0

/* The 90 degree sector of the monster's frame the target stands in, as a SIDE_*: its offset
 * against the two rows with dot products, no trig. The rows may carry the monster's size,
 * so each dot is taken over its row's length (squared, to avoid the root). */
static unsigned side_of(uint32_t ent)
{
    const uint32_t rot = ent + MHFU_ENTITY_ROTATION;
    const uint32_t address = mhfu_move_target_pos(ent);
    const float delta_x = mhfu_mem_read_f32(address) - mhfu_mem_read_f32(ent + MHFU_ENTITY_POSITION);
    const float delta_z = mhfu_mem_read_f32(address + 8) - mhfu_mem_read_f32(ent + MHFU_ENTITY_POSITION + 8);
    const float forward_x = mhfu_mem_read_f32(rot + 4 * ROW_FORWARD);
    const float forward_z = mhfu_mem_read_f32(rot + 4 * (ROW_FORWARD + 2));
    const float left_x = mhfu_mem_read_f32(rot + 4 * ROW_LEFT);
    const float left_z = mhfu_mem_read_f32(rot + 4 * (ROW_LEFT + 2));
    const float forward_dot = delta_x * forward_x + delta_z * forward_z, left_dot = delta_x * left_x + delta_z * left_z;
    if (forward_dot * forward_dot * (left_x * left_x + left_z * left_z) >= left_dot * left_dot * (forward_x * forward_x + forward_z * forward_z))
        return forward_dot >= 0 ? SIDE_FRONT : SIDE_BEHIND;
    return left_dot >= 0 ? SIDE_LEFT : SIDE_RIGHT;
}

/* HP * 100 against percent * MAX_HP; both fit 32 bits (u16 times 100, s16 times u16) */
static int hp_cmp(uint32_t ent, int16_t percent)
{
    const int32_t health = (int32_t)mhfu_mem_read_u16(ent + MHFU_ENTITY_HP) * 100;
    const int32_t limit = (int32_t)percent * (int32_t)mhfu_mem_read_u16(ent + MHFU_ENTITY_MAX_HP);
    return health < limit ? -1 : health > limit;
}

/* the conditions whose arg is a counter */
static int is_var_cond(uint8_t opcode)
{
    return opcode == MHFU_EM_COND_VAR_AT_LEAST || opcode == MHFU_EM_COND_VAR_BELOW
        || opcode == MHFU_EM_COND_VAR_EQUAL;
}

/* one condition holds on ent; an op it does not know never does */
static int cond_ok(const mhfu_em_op_t *condition, uint32_t ent)
{
    const int var = is_var_cond(condition->op) && condition->arg < MHFU_EM_VARS ? g_board->vars[condition->arg] : 0;
    switch (condition->op) {
    case MHFU_EM_COND_HP_AT_LEAST: return hp_cmp(ent, condition->value) >= 0;
    case MHFU_EM_COND_HP_BELOW:    return hp_cmp(ent, condition->value) < 0;
    case MHFU_EM_COND_BROKEN:      return condition->arg < 8 && ((g_board->broken >> condition->arg) & 1);
    case MHFU_EM_COND_NOT_BROKEN:  return condition->arg < 8 && !((g_board->broken >> condition->arg) & 1);
    case MHFU_EM_COND_ENRAGED:     return (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS)
                                           & MHFU_MONSTER_FLAG_ENRAGED) != 0;
    case MHFU_EM_COND_CALM:        return (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS)
                                           & MHFU_MONSTER_FLAG_ENRAGED) == 0;
    case MHFU_EM_COND_SIDE:        return (condition->arg & side_of(ent)) != 0;
    case MHFU_EM_COND_CHANCE:
        return condition->value >= 100 || (condition->value > 0 && rng_next() % 100 < (uint32_t)condition->value);
    case MHFU_EM_COND_VAR_AT_LEAST: return var >= condition->value;
    case MHFU_EM_COND_VAR_BELOW:    return var < condition->value;
    case MHFU_EM_COND_VAR_EQUAL:    return var == condition->value;
    default:                        return 0;
    }
}

/* every condition of r holds on ent; the chances are rolled last, only if the rest held */
static int conds_hold(const cfg_rule_t *rule, uint32_t ent)
{
    int chance = 0;
    for (int index = 0; index < MHFU_EM_CONDS; index++) {
        const mhfu_em_op_t *condition = &rule->conds[index];
        if (condition->op == MHFU_EM_COND_CHANCE) chance = 1;
        else if (condition->op && !cond_ok(condition, ent)) return 0;
    }
    for (int index = 0; chance && index < MHFU_EM_CONDS; index++)
        if (rule->conds[index].op == MHFU_EM_COND_CHANCE && !cond_ok(&rule->conds[index], ent)) return 0;
    return 1;
}

/* the effects whose arg is a counter */
static int is_var_effect(uint8_t opcode)
{
    return opcode == MHFU_EM_EFFECT_VAR_ADD || opcode == MHFU_EM_EFFECT_VAR_SET;
}

/* r's effects on the board and the monster */
static void apply(const cfg_rule_t *rule, uint32_t ent)
{
    for (int index = 0; index < MHFU_EM_EFFECTS; index++) {
        const mhfu_em_op_t *effect = &rule->effects[index];
        if (is_var_effect(effect->op) && effect->arg >= MHFU_EM_VARS) continue;
        switch (effect->op) {
        case MHFU_EM_EFFECT_VAR_ADD: g_board->vars[effect->arg] = sat16(g_board->vars[effect->arg] + effect->value); break;
        case MHFU_EM_EFFECT_VAR_SET: g_board->vars[effect->arg] = effect->value; break;
        case MHFU_EM_EFFECT_ENRAGE:  enrage(ent); break;
        case MHFU_EM_EFFECT_CALM:    calm(ent); break;
        default: break;
        }
    }
}

/* what an AI frame saw, for the rules */
typedef struct {
    uint16_t edges;   /* the monster events raised, bit kind */
    uint16_t signals;    /* the signals taken, bit index */
    uint8_t  parts;   /* the parts that flinched */
    uint8_t  broke;   /* the parts that broke */
} seen_t;

static int part_of(const cfg_rule_t *rule, uint8_t parts)
{
    return rule->part == MHFU_EM_ANY_PART || (rule->part < 8 && ((parts >> rule->part) & 1));
}

static int quiet(const cfg_rule_t *rule) { return (rule->flags & MHFU_EM_RULE_NO_PLAY) != 0; }

/* rule r fires on ent this frame, given what the frame saw. A rule on the flinch that plays goes
 * through the reaction replacement. */
static int holds(const cfg_rule_t *rule, uint32_t ent, const volatile mhfu_move_state_t *move_state,
                 const seen_t *seen)
{
    if (rule->event == MHFU_MONSTER_FLINCH && !quiet(rule)) return 0;
    if (rule->event && (!((seen->edges >> rule->event) & 1)
                  || !part_of(rule, rule->event == MHFU_MONSTER_PART_BROKEN ? seen->broke : seen->parts)))
        return 0;
    if (rule->signal && (rule->signal > MHFU_EM_SIGNALS || !((seen->signals >> (rule->signal - 1)) & 1)))
        return 0;
    return gates(rule, ent, move_state) && conds_hold(rule, ent);
}

/* every fire, whichever path: the budget, the clock, the effects; a rule that plays restarts the
 * pair's dwell, one that plays nothing leaves it */
static void count_fire(cfg_rule_t *rule, uint32_t ent)
{
    if (rule->left != MHFU_EM_UNLIMITED) rule->left--;
    rule->fired++;
    rule->last_fire = g_config->ai_ticks;
    g_config->brain_fires++;
    if (!quiet(rule)) dwell_of(ent)->frames = 0;
    apply(rule, ent);
}

static int fire(cfg_rule_t *rule, uint32_t ent, const volatile mhfu_move_state_t *move_state)
{
    if (!quiet(rule)) {
        if (rule->play_move) {
            if (!play_slot(ent, rule->play_move - 1u, move_state, rule->force)) return 0;
        } else {
            enter(ent, rule->to_main, rule->to_sub, rule->mode);
        }
    }
    count_fire(rule, ent);
    return 1;
}

/* a live rule's own move, if it plays one */
static const volatile mhfu_em_own_t *rule_move(const cfg_rule_t *rule)
{
    if (!rule->left || !rule->play_move || rule->play_move > MHFU_EM_MOVES
        || !g_moves->moves[rule->play_move - 1].valid)
        return 0;
    return &g_moves->moves[rule->play_move - 1];
}

/* a rule on the flinch with a move to play: what the replacement may enter */
static const volatile mhfu_em_own_t *flinch_move(const cfg_rule_t *rule)
{
    return rule->event == MHFU_MONSTER_FLINCH ? rule_move(rule) : 0;
}

static int g_reacts;                       /* the brain owns the reaction replacement */
static uint8_t g_armed[MHFU_EM_RULES];     /* 1: rule i's gates and conditions held when armed */

/* The replacement entered the carrier in place of a flinch in the last host step: a rule on the
 * break that flinch made, whose gates and conditions hold and whose own move rides that carrier,
 * else the first rule armed for it whose part flinched, hands the move player its move, which the
 * step starts. */
static int react_take(uint32_t ent, const volatile mhfu_move_state_t *move_state, const seen_t *seen)
{
    if (!g_reacts || !mhfu_move_react_pending(ent)) return 0;
    uint8_t flinched = mhfu_mem_read_u8(ent + MHFU_ENTITY_FLINCH_MASK);
    cfg_rule_t *first = 0;
    for (int index = 0; index < MHFU_EM_RULES && ((seen->edges >> MHFU_MONSTER_PART_BROKEN) & 1); index++) {
        cfg_rule_t *rule = &g_config->rules[index];
        const volatile mhfu_em_own_t *own_move = rule_move(rule);
        if (rule->event == MHFU_MONSTER_PART_BROKEN && own_move && part_of(rule, seen->broke) && gates(rule, ent, move_state)
            && own_move->move.carrier_main == g_config->react_to_main
            && own_move->move.carrier_sub == g_config->react_to_sub && conds_hold(rule, ent)) {
            first = rule;
            break;
        }
    }
    for (int index = 0; index < MHFU_EM_RULES && !first; index++) {
        cfg_rule_t *rule = &g_config->rules[index];
        if (g_armed[index] && flinch_move(rule) && part_of(rule, flinched)) first = rule;
    }
    if (!first) return 1;   /* the rules went meanwhile: the carrier runs as it is */
    const volatile mhfu_em_own_t *own_move = &g_moves->moves[first->play_move - 1];
    mhfu_move_react_take((const mhfu_move_t *)&own_move->move, steer_of(own_move));
    tag(ent, first->play_move - 1u, move_state);
    count_fire(first, ent);
    return 1;
}

/* The parts the rules on the flinch take in the host step that follows, with their gates and
 * conditions as they stand now (a chance is rolled now), on the first such rule's carrier. Off
 * once no rule on the flinch that plays is installed. */
static void react_arm(uint32_t ent, const volatile mhfu_move_state_t *move_state)
{
    int any = 0, have = 0;
    uint8_t parts = 0, carrier_main = 0, carrier_sub = 0;
    for (int index = 0; index < MHFU_EM_RULES; index++) {
        g_armed[index] = 0;
        const cfg_rule_t *rule = &g_config->rules[index];
        if (rule->event != MHFU_MONSTER_FLINCH || !rule->left || quiet(rule)) continue;
        any = 1;
        const volatile mhfu_em_own_t *own_move = flinch_move(rule);
        if (!own_move || !gates(rule, ent, move_state)) continue;
        if (have && (own_move->move.carrier_main != carrier_main || own_move->move.carrier_sub != carrier_sub)) continue;
        if (!conds_hold(rule, ent)) continue;
        if (!have) {
            carrier_main = own_move->move.carrier_main;
            carrier_sub = own_move->move.carrier_sub;
            have = 1;
        }
        parts |= rule->part == MHFU_EM_ANY_PART ? 0xFF : (uint8_t)(1u << (rule->part & 7));
        g_armed[index] = 1;
    }
    if (!any) {
        if (g_reacts) mhfu_move_react_arm(0, 0, 0, 0);
        g_reacts = 0;
        return;
    }
    em_vhook_cfg_t *config = g_config;
    if (!g_reacts || config->react_ent != ent || config->react_parts != parts
        || (have && (config->react_to_main != carrier_main || config->react_to_sub != carrier_sub)))
        mhfu_move_react_arm(ent, parts, have ? carrier_main : config->react_to_main,
                            have ? carrier_sub : config->react_to_sub);
    g_reacts = 1;
}

/* The rules of one kind in slot order. Those that play nothing (quiet) all fire where they hold;
 * of those that play, the first that fires ends the scan. */
static void scan(uint32_t ent, const volatile mhfu_move_state_t *move_state, const seen_t *seen,
                 int quiet_rules)
{
    for (int index = 0; index < MHFU_EM_RULES; index++) {
        cfg_rule_t *rule = &g_config->rules[index];
        if (!rule->left || quiet(rule) != quiet_rules) continue;
        if (holds(rule, ent, move_state, seen) && fire(rule, ent, move_state) && !quiet_rules) break;
    }
}

/* The rules that play nothing keep the counters and flags, so they run first, whatever the frame
 * does and wherever they sit among the others: the events of the frame count, and the rules that
 * play see the counters as this frame left them. Then at most one thing played or entered; 1 when
 * a replaced reaction waits for the step. */
static int act(uint32_t ent, const volatile mhfu_move_state_t *move_state, const seen_t *seen)
{
    scan(ent, move_state, seen, 1);
    int took = 0, plays = 0;
    const int due = chain_due(ent, move_state);
    if (g_moves->req_ent == ent) {
        g_moves->req_ent = 0;
        play_request(ent, g_moves->req_slot, move_state, (int)g_moves->req_force);
    } else if (react_take(ent, move_state, seen)) {
        took = 1;
    } else if (due >= 0) {
        if (play_slot(ent, successor(due, ent), move_state, move_state->move.force)) g_moves->chained++;
        else g_moves->tag_slot = MHFU_EM_NO_MOVE;   /* an empty AFTER: not again */
    } else {
        plays = 1;
    }
    if (plays) scan(ent, move_state, seen, 0);
    return took;
}

/* The tail cut runs to its drop: ent is in the cut with SEVERED, TAIL_DROP has yet to run, and
 * its model has the mesh the dropped tail draws (a one-mesh port crashes it, so it keeps leaving
 * the cut as before). TAIL_DROP enters (4,15), which ends the wait. */
static int cut_waits(uint32_t ent)
{
    if (pair_of(ent) != CUT_PAIR || !(mhfu_mem_read_u8(ent + MHFU_ENTITY_SEVERED) & 1)
        || (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & TAIL_DROPPED))
        return 0;
    uint32_t pmo = mhfu_mem_read_u32(ent + MHFU_ENTITY_PMO);
    return pmo && mhfu_mem_read_u16(pmo + MHFU_PMO_MESH_COUNT) > TAIL_MESH;
}

extern "C" int mhfu_em_cut_waits(uint32_t entity) { return entity && cut_waits(entity); }

/* the pair mhfu_em_request asked for, through the engine's dispatcher */
static void request(uint32_t ent)
{
    em_vhook_cfg_t *config = g_config;
    if (!config->req_pending) return;
    uint8_t main_state = config->req_main, sub_state = config->req_sub, mode = config->req_mode;
    config->req_pending = 0;
    config->req_done++;
    enter(ent, main_state, sub_state, mode);
    config->req_result = pair_of(ent);
    dwell_of(ent)->frames = 0;   /* the pair just changed: its dwell restarts */
}

/* The events of the AI frames the cut waited reach the rules in the first one after it; the
 * signals stay raised on the board until a frame takes them. */
static void hold(uint32_t ent, const seen_t *seen)
{
    if (g_tail->held_ent != ent) {
        g_tail->held_edges = 0;
        g_tail->held_parts = 0;
        g_tail->held_broke = 0;
    }
    g_tail->held_ent = ent;
    g_tail->held_edges |= seen->edges;
    g_tail->held_parts |= seen->parts;
    g_tail->held_broke |= seen->broke;
}

/* adds what the cut held to s */
static void held(uint32_t ent, seen_t *seen)
{
    if (g_tail->held_ent != ent) return;
    seen->edges |= g_tail->held_edges;
    seen->parts |= g_tail->held_parts;
    seen->broke |= g_tail->held_broke;
    g_tail->held_ent = 0;
    g_tail->held_edges = 0;
    g_tail->held_parts = 0;
    g_tail->held_broke = 0;
}

static uint32_t brain(uint32_t ent)
{
    if (!g_board->entity) board_reset(ent);   /* unclaimed: the first monster seen owns it */
    if (g_threshold_pending && ent == g_board->entity) {
        g_threshold_pending = 0;
        threshold_sync(ent);
    }
    const int waits = cut_waits(ent);
    if (waits) g_tail->waits++;
    else request(ent);
    uint32_t pair = pair_of(ent);
    /* the stub kept the pair the last AI frame ended in, its rules and step done: its monster's */
    if (dwell_t *last = dwell_find(g_dwell_ran)) last->pair = g_config->prev_pair;
    g_dwell_ran = ent;
    dwell_t *own = dwell_of(ent);
    own->seen = g_config->ai_ticks;
    own->frames = pair == own->pair ? own->frames + 1 : 0;
    const uint32_t address = mhfu_move_target_pos(ent);
    float delta_x = mhfu_mem_read_f32(ent + MHFU_ENTITY_POSITION) - mhfu_mem_read_f32(address);
    float delta_z = mhfu_mem_read_f32(ent + MHFU_ENTITY_POSITION + 8) - mhfu_mem_read_f32(address + 8);
    own->previous_distance_squared = own->distance_squared;
    own->distance_squared = f32_bits(delta_x * delta_x + delta_z * delta_z);
    fat_frame(ent, pair);
    const volatile mhfu_move_state_t *move_state = mhfu_move_state();
    if (!move_state || !g_moves) return 0;
    chg_frame(ent, pair, move_state);
    seen_t seen = {};
    seen.edges = mhfu_monster_events_frame(ent, move_state->entity == ent && move_state->skipping, &seen.parts,
                                           &seen.broke);
    g_board->broken |= seen.broke;
    if (waits) {
        hold(ent, &seen);
        return 0;
    }
    seen.signals = take_signals();
    take_rage(ent);
    held(ent, &seen);
    if (!act(ent, move_state, &seen)) react_arm(ent, move_state);
    return 0;
}

/* --- the tail tip: OBJ_VTABLE.BRAIN's post, after POSE_UPDATE and ATTACH, before the draw. ---
 * Each pair's JOINT.POSE from its carrier, on every entity of the wrapped species, until the
 * drop. On the game thread at ~30 Hz an entity: no allocation, no log. */
static void tip(uint32_t ent)
{
    const uint32_t pair_count = g_tail->count;
    if (!pair_count || mhfu_mem_read_u32(ent + MHFU_ENTITY_VTABLE) != g_tail->vtable
        || (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & TAIL_DROPPED))
        return;
    const uint32_t joints = mhfu_mem_read_u32(ent + MHFU_ENTITY_JOINTS);
    const uint32_t count = mhfu_mem_read_u16(ent + MHFU_ENTITY_JOINT_COUNT);
    if (!joints) return;
    for (uint32_t index = 0; index < pair_count && index < MHFU_EM_TIP_MAX; index++) {
        const uint32_t dest_joint = g_tail->pairs[index][0], source_joint = g_tail->pairs[index][1];
        if (dest_joint >= count || source_joint >= count) continue;
        const uint32_t dest_address = joints + dest_joint * MHFU_JOINT_SIZE + MHFU_JOINT_POSE;
        const uint32_t from = joints + source_joint * MHFU_JOINT_SIZE + MHFU_JOINT_POSE;
        for (uint32_t offset = 0; offset < 4 * MHFU_JOINT_POSE_COUNT; offset += 4)
            mhfu_mem_write_u32(dest_address + offset, mhfu_mem_read_u32(from + offset));
    }
    g_tail->copies++;
}

/* --- the look: the same post. --- */

/* The joints of `neck` turned by `angle` about its own place, in the matrices at `field`. */
static void look_bend(uint32_t joints, uint32_t field, const mhfu_em_neck_t *neck, int16_t angle)
{
    const uint32_t place = joints + neck->joint * MHFU_JOINT_SIZE + field + 12 * 4;
    const float x = mhfu_mem_read_f32(place), z = mhfu_mem_read_f32(place + 8);
    float sine, cosine;
    mhfu_steer_sincos((uint16_t)angle, &sine, &cosine);
    for (uint32_t joint = neck->joint; joint < neck->end; joint++) {
        float matrix[16];
        const uint32_t address = joints + joint * MHFU_JOINT_SIZE + field;
        for (uint32_t cell = 0; cell < 16; cell++) matrix[cell] = mhfu_mem_read_f32(address + 4 * cell);
        look_turn(matrix, x, z, sine, cosine);
        for (uint32_t cell = 0; cell < 16; cell++) mhfu_mem_write_f32(address + 4 * cell, matrix[cell]);
    }
}

/* The brain leaves the pose alone in some frames (a monster off the hunter's section), and what we
 * turned is still turned then: `look_posed` knows it. */
static void look(uint32_t ent)
{
    const uint32_t joint_count = g_look_joints;
    if (!joint_count || mhfu_mem_read_u32(ent + MHFU_ENTITY_VTABLE) != g_tail->vtable) return;
    dwell_t *own = dwell_find(ent);
    const uint32_t joints = mhfu_mem_read_u32(ent + MHFU_ENTITY_JOINTS);
    const uint32_t count = mhfu_mem_read_u16(ent + MHFU_ENTITY_JOINT_COUNT);
    if (!own || !joints) return;
    for (uint32_t index = 0; index < joint_count; index++)
        if (g_look.joints[index].end > count) return;
    const uint32_t first = joints + g_look.joints[0].joint * MHFU_JOINT_SIZE;
    const uint32_t posed = joints + g_look.joints[joint_count - 1].joint * MHFU_JOINT_SIZE + MHFU_JOINT_POSE;
    if (mhfu_mem_read_u32(posed) == own->look_posed[0] && mhfu_mem_read_u32(posed + 8) == own->look_posed[1])
        return;
    const uint32_t input = mhfu_mem_read_u16(ent + MHFU_ENTITY_ANIM_INPUT);
    float rate = mhfu_mem_read_u8(ent + MHFU_ENTITY_COMBAT_MODE) == 1 ? look_rate(&g_look, input) : 0;
    int32_t wanted = 0;
    if (rate > 0) {
        const float place[3] = {mhfu_mem_read_f32(first + MHFU_JOINT_POSITION), 0,
                                mhfu_mem_read_f32(first + MHFU_JOINT_POSITION + 8)};
        const uint32_t address = mhfu_move_target_pos(ent);
        const mhfu_vec3_t target = {mhfu_mem_read_f32(address), 0, mhfu_mem_read_f32(address + 8)};
        wanted = mhfu_steer_angle(place, &target, mhfu_move_yaw(ent));
    } else {
        rate = LOOK_BACK;
    }
    const int32_t sum = look_sum(&g_look);
    int turned = 0;
    for (uint32_t index = 0; index < joint_count; index++) {
        const mhfu_em_neck_t *neck = &g_look.joints[index];
        const int16_t angle = look_step(own->look[index], wanted, neck->reach, sum, rate);
        own->look[index] = angle;
        if (!angle) continue;
        look_bend(joints, MHFU_JOINT_POSE, neck, angle);
        look_bend(joints, MHFU_JOINT_WORLD, neck, angle);
        turned = 1;
    }
    own->look_posed[0] = turned ? mhfu_mem_read_u32(posed) : 0;
    own->look_posed[1] = turned ? mhfu_mem_read_u32(posed + 8) : 0;
    g_look_frames += (uint32_t)turned;
}

/* The damage grid of a monster whose charge picks it, over the one its species' step wrote. */
static void chg_grid(uint32_t ent)
{
    const chg_t *charge = g_charge;
    if (charge->enabled && charge->cfg.grid && ent == g_board->entity)
        mhfu_mem_write_u8(ent + MHFU_ENTITY_HITZONE_STATE, charge->charged ? charge->cfg.grid : 0);
}

/* what the brain slot's wrapper runs after the species brain */
static void posed(uint32_t ent)
{
    chg_grid(ent);
    tip(ent);
    look(ent);
}

#ifndef MHFU_HOST
static void posed_post(mhfu_regs_t *regs) { posed(regs->a0); }
#endif

/* ------------------------------------------------------------ public API */

extern "C" int mhfu_em_installed(void) { return g_installed; }

/* `count` 0 clears; MHFU_EM_UNLIMITED is standing. */
extern "C" void mhfu_em_substitute(int slot, uint8_t from_mask, uint8_t from_sub,
                                    uint8_t to_main, uint8_t to_sub, uint32_t count)
{
    if (!g_config || slot < 0 || slot >= MHFU_EM_SUBS) return;
    cfg_sub_t *substitution = &g_config->subs[slot];
    /* order: disable first (left = 0 is the stub's off switch), then the
     * bytes, then enable — a dispatch racing in between sees off or the
     * complete new entry, never a half-written one */
    substitution->left = 0;
    substitution->from_mask = count ? from_mask : 0;
    substitution->from_sub  = from_sub;
    substitution->to_main   = to_main;
    substitution->to_sub    = to_sub;
    substitution->left      = count;
    if (count)
        mhfu_log("[%s] substitute[%d]: main mask 0x%02X sub %s -> (%u,%u) x%s",
                 OWNER, slot, from_mask,
                 from_sub == MHFU_EM_SUB_ANY ? "any" : "exact", to_main, to_sub,
                 count == MHFU_EM_UNLIMITED ? "standing" : "n");
    else
        mhfu_log("[%s] substitute[%d]: cleared", OWNER, slot);
}

#ifdef MHFU_HOST
static mhfu_em_step_fn g_host_step;   /* a host pointer does not fit the config word */
#endif

extern "C" void mhfu_em_step(mhfu_em_step_fn callback)
{
    if (g_config) g_config->step_fn = (uint32_t)(uintptr_t)callback;
#ifdef MHFU_HOST
    g_host_step = callback;
#endif
}

extern "C" void mhfu_em_mute_events(uint32_t entity)
{
    if (g_config) g_config->mute_ent = entity;
}

/* A pair to enter on the next AI frame, through the engine's dispatcher. */
extern "C" int mhfu_em_request(uint8_t main_state, uint8_t sub_state, uint8_t mode)
{
    if (!g_config || !g_installed) return 0;
    g_config->req_pending = 0;
    g_config->req_main = main_state;
    g_config->req_sub  = sub_state;
    g_config->req_mode = mode;
    g_config->req_pending = 1;
    return 1;
}

/* Why a rule cannot hold, or NULL: the framework refuses to run what it would misread. */
static const char *op_error(const mhfu_em_op_t *operation, int cond)
{
    if (!operation->op) return 0;
    if (operation->op > (cond ? MHFU_EM_COND_COUNT : MHFU_EM_EFFECT_COUNT)) return "an op it does not know";
    if (cond ? is_var_cond(operation->op) : is_var_effect(operation->op))
        return operation->arg < MHFU_EM_VARS ? 0 : "a counter past the board";
    if (!cond) return 0;
    if (operation->op == MHFU_EM_COND_BROKEN || operation->op == MHFU_EM_COND_NOT_BROKEN)
        return operation->arg < 8 ? 0 : "a part past 7";
    if (operation->op == MHFU_EM_COND_SIDE) return (operation->arg & SIDES) ? 0 : "a side mask with no side";
    return 0;
}

static const char *rule_error(const mhfu_em_rule_t *rule)
{
    if (rule->on > MHFU_MONSTER_KINDS) return "an event it cannot take";
    if (rule->on == MHFU_MONSTER_FLINCH && !(rule->flags & MHFU_EM_RULE_NO_PLAY) && !rule->play_move)
        return "the flinch plays an own move";
    if (rule->signal > MHFU_EM_SIGNALS) return "a signal it cannot take";
    if (rule->on && rule->signal) return "one trigger, an event or a signal";
    if (!rule->from_mask && !rule->from_move && !rule->on && !rule->signal) return "no trigger";
    for (int index = 0; index < MHFU_EM_CONDS; index++)
        if (const char *error = op_error(&rule->conds[index], 1)) return error;
    for (int index = 0; index < MHFU_EM_EFFECTS; index++)
        if (const char *error = op_error(&rule->effects[index], 0)) return error;
    return 0;
}

/* A native brain rule; NULL clears the slot. Distances go into the block squared,
 * as raw f32 bits, which is what the brain compares. */
extern "C" void mhfu_em_rule(int slot, const mhfu_em_rule_t *rule)
{
    if (!g_config || slot < 0 || slot >= MHFU_EM_RULES) return;
    cfg_rule_t *config = &g_config->rules[slot];
    config->left = 0;                                    /* off while we write */
    const char *bad = rule ? rule_error(rule) : 0;
    if (!rule || rule->count == 0 || bad) {
        config->from_mask = 0;
        config->from_move = 0;
        config->event = 0;
        config->signal = 0;
        mhfu_log("[%s] rule[%d]: cleared%s%s", OWNER, slot, bad ? ": " : "", bad ? bad : "");
        return;
    }
    const int none = (rule->flags & MHFU_EM_RULE_NO_PLAY) != 0;
    float low = rule->dist_lo < 0 ? 0 : rule->dist_lo;
    float high = rule->dist_hi < 0 ? 0 : rule->dist_hi;
    config->from_mask  = rule->from_mask;
    config->from_sub   = rule->from_sub;
    config->to_main    = rule->to_main;
    config->to_sub     = rule->to_sub;
    config->mode       = rule->mode;
    config->flags      = rule->flags;
    config->from_move  = rule->from_move;
    config->play_move  = none ? 0 : rule->play_move;
    config->event         = rule->on;
    config->part       = rule->part;
    config->force      = rule->force;
    config->signal     = rule->signal;
    for (int index = 0; index < MHFU_EM_CONDS; index++)   config->conds[index] = rule->conds[index];
    for (int index = 0; index < MHFU_EM_EFFECTS; index++) config->effects[index] = rule->effects[index];
    config->min_frames = rule->min_frames;
    config->min_distance_squared      = f32_bits(low * low);
    config->max_distance_squared      = f32_bits(high * high);
    config->cooldown   = rule->cooldown;
    config->fired      = 0;
    config->last_fire  = 0;
    config->left       = rule->count;
    mhfu_log("[%s] rule[%d]: on %s part %d signal %d, from main mask 0x%02X sub %s / own move %d, "
             ">=%u frames, d in [%d,%d)%s%s -> %s (%u,%u,m%u) / own move %d, cooldown %u, x%s",
             OWNER, slot, rule->on ? mhfu_monster_event_names[rule->on - 1] : "-",
             rule->part == MHFU_EM_ANY_PART ? -1 : (int)rule->part, (int)rule->signal - 1, rule->from_mask,
             rule->from_sub == MHFU_EM_SUB_ANY ? "any" : "exact", (int)rule->from_move - 1,
             (unsigned)rule->min_frames, (int)low, (int)high,
             (rule->flags & MHFU_EM_RULE_RECEDING) ? ", receding" : "",
             (rule->flags & MHFU_EM_RULE_CLOSING)  ? ", closing"  : "",
             none ? "no play" : "enter", rule->to_main, rule->to_sub, rule->mode, (int)rule->play_move - 1,
             (unsigned)rule->cooldown, rule->count == MHFU_EM_UNLIMITED ? "standing" : "n");
}

extern "C" void mhfu_em_clear(void)
{
    if (!g_config) return;
    g_config->req_pending = 0;
    if (g_moves) g_moves->req_ent = 0;
    for (int index = 0; index < MHFU_EM_SUBS; index++)  { g_config->subs[index].left = 0; g_config->subs[index].from_mask = 0; }
    for (int index = 0; index < MHFU_EM_RULES; index++) {
        cfg_rule_t *rule = &g_config->rules[index];
        rule->left = 0;
        rule->from_mask = rule->from_move = rule->event = rule->signal = 0;
        g_armed[index] = 0;
    }
    if (g_reacts) mhfu_move_react_arm(0, 0, 0, 0);
    g_reacts = 0;
    g_tail->held_ent = 0;
    g_gate_percent = 0;
    g_natural = 1;
    g_threshold_pending = 1;
    fat_off();
    chg_off();
}

/* --- the tail tip --- */

static int g_brain_wrapped;   /* OBJ_VTABLE.BRAIN carries posed() */

/* count off while the pairs are written, as a rule's LEFT */
extern "C" int mhfu_em_tip(const uint8_t (*pairs)[2], int pair_count)
{
    if (!g_tail || !g_installed || !g_brain_wrapped || pair_count < 0 || pair_count > MHFU_EM_TIP_MAX || (pair_count && !pairs))
        return 0;
    g_tail->count = 0;
    for (int index = 0; index < pair_count; index++) {
        g_tail->pairs[index][0] = pairs[index][0];
        g_tail->pairs[index][1] = pairs[index][1];
    }
    g_tail->count = (uint32_t)pair_count;
    mhfu_log("[%s] tail tip: %d pair(s)", OWNER, pair_count);
    return 1;
}

/* off while it is written, as the tip */
extern "C" int mhfu_em_look(const mhfu_em_look_t *wanted)
{
    if (!g_installed || !g_brain_wrapped) return 0;
    g_look_joints = 0;
    if (!wanted) return 1;
    if (const char *bad = look_check(wanted)) {
        mhfu_log("[%s] look: refused, %s", OWNER, bad);
        return 0;
    }
    copy_words(&g_look, wanted, sizeof(g_look));
    g_look_joints = wanted->joint_count;
    mhfu_log("[%s] look: %u joint(s), %u clip(s)", OWNER, (unsigned)wanted->joint_count,
             (unsigned)wanted->clip_count);
    return 1;
}

/* --- own moves --- */

extern "C" void mhfu_em_moves_clear(void)
{
    if (!g_moves) return;
    g_moves->req_ent = 0;
    for (int index = 0; index < MHFU_EM_MOVES; index++) g_moves->moves[index].valid = 0;
    no_combos();
    g_moves->key_top = g_moves->sample_top = g_moves->lunge_top = g_moves->turn_top = 0;
    g_moves->extra_top = 0;
}

/* Where a pool of `top` units of `size` bytes holds the `n` units of `run` byte for byte, the
 * first such place in the whole pool; `top` where it does not (a run of none is anywhere: 0).
 * mhfu_port.moves.Pools is this rule on the Python side. */
static uint32_t find_run(const volatile void *pool, uint32_t top, const void *run, uint32_t count,
                         unsigned size)
{
    if (!count) return 0;
    const volatile uint8_t *pool_bytes = (const volatile uint8_t *)pool;
    const uint8_t *run_bytes = (const uint8_t *)run;
    for (uint32_t start = 0; start + count <= top; start++) {
        uint32_t offset = 0;
        while (offset < count * size && pool_bytes[start * size + offset] == run_bytes[offset]) offset++;
        if (offset == count * size) return start;
    }
    return top;
}

/* A slot is rewritten off (VALID 0) and what its keys, samples, turns and lunge need appended,
 * unless the pool holds that run already (a run is shared, never moved): a brain that reads the
 * slot meanwhile sees it empty, and the runs a rewrite leaves behind wait for
 * mhfu_em_moves_clear. */
extern "C" int mhfu_em_move(int slot, const mhfu_move_t *move, const mhfu_steer_spec_t *spec,
                            const mhfu_em_next_t *next)
{
    if (!g_moves || !move || !spec || !next || slot < 0 || slot >= MHFU_EM_MOVES) return 0;
    uint32_t key_count = spec->key_count > MHFU_STEER_KEYS ? MHFU_STEER_KEYS : spec->key_count;
    uint32_t sample_count = spec->sample_count > MHFU_STEER_SAMPLES ? MHFU_STEER_SAMPLES : spec->sample_count;
    uint32_t turn_count = spec->turn_count > MHFU_STEER_TURNS ? MHFU_STEER_TURNS : spec->turn_count;
    uint32_t extra_count = spec->extra_count > MHFU_STEER_EXTRAS ? MHFU_STEER_EXTRAS : spec->extra_count;
    volatile mhfu_em_own_t *own_move = &g_moves->moves[slot];
    const bool lunge = spec->lunge.hi != 0;
    const uint32_t key_at = find_run(g_moves->keys, g_moves->key_top, spec->keys, key_count, sizeof(uint16_t));
    const uint32_t sample_at =
        find_run(g_moves->samples, g_moves->sample_top, spec->samples, sample_count, sizeof(mhfu_travel_sample_t));
    const uint32_t turn_at = find_run(g_moves->turns, g_moves->turn_top, spec->turns, turn_count, sizeof(int16_t));
    const uint32_t lunge_at =
        lunge ? find_run(g_moves->lunges, g_moves->lunge_top, &spec->lunge, 1, sizeof(mhfu_steer_lunge_t)) : 0;
    const uint32_t extra_at =
        find_run(g_moves->extras, g_moves->extra_top, spec->extras, extra_count, sizeof(mhfu_steer_t));
    const bool extra_new = extra_at == g_moves->extra_top && extra_count;
    const bool key_new = key_at == g_moves->key_top && key_count;
    const bool sample_new = sample_at == g_moves->sample_top && sample_count;
    const bool turn_new = turn_at == g_moves->turn_top && turn_count;
    const bool lunge_new = lunge && lunge_at == g_moves->lunge_top;
    if (key_new && g_moves->key_top + key_count > MHFU_EM_KEYS) {
        mhfu_log("[%s] own move %d: %u turn keys, %u left", OWNER, slot, (unsigned)key_count,
                 (unsigned)(MHFU_EM_KEYS - g_moves->key_top));
        return 0;
    }
    if (sample_new && g_moves->sample_top + sample_count > MHFU_EM_SAMPLES) {
        mhfu_log("[%s] own move %d: %u travel samples, %u left", OWNER, slot, (unsigned)sample_count,
                 (unsigned)(MHFU_EM_SAMPLES - g_moves->sample_top));
        return 0;
    }
    if (turn_new && g_moves->turn_top + turn_count > MHFU_EM_TURNS) {
        mhfu_log("[%s] own move %d: %u code-turn values, %u left", OWNER, slot, (unsigned)turn_count,
                 (unsigned)(MHFU_EM_TURNS - g_moves->turn_top));
        return 0;
    }
    if (lunge_new && g_moves->lunge_top >= MHFU_EM_LUNGES) {
        mhfu_log("[%s] own move %d: no room for a lunge (%d)", OWNER, slot, MHFU_EM_LUNGES);
        return 0;
    }
    if (extra_new && g_moves->extra_top + extra_count > MHFU_EM_EXTRAS) {
        mhfu_log("[%s] own move %d: %u extra turns, %u left", OWNER, slot, (unsigned)extra_count,
                 (unsigned)(MHFU_EM_EXTRAS - g_moves->extra_top));
        return 0;
    }
    own_move->valid = 0;
    mhfu_move_t own;
    copy_words(&own, move, sizeof(own));
    own.hold_script = 0;
    if (next->after.slot != MHFU_EM_NO_MOVE) follow(&own);   /* so AFTER plays before the host brain picks */
    copy_words(&own_move->move, &own, sizeof(own));
    copy_words(&own_move->steer, &spec->steer, sizeof(spec->steer));
    if (key_new) {
        for (uint32_t index = 0; index < key_count; index++) g_moves->keys[key_at + index] = spec->keys[index];
        g_moves->key_top += key_count;
    }
    own_move->key_at = (uint16_t)key_at;
    own_move->key_count = (uint16_t)key_count;
    if (sample_new) {
        copy_words(&g_moves->samples[sample_at], spec->samples, sample_count * sizeof(mhfu_travel_sample_t));
        g_moves->sample_top += sample_count;
    }
    own_move->sample_at = (uint16_t)sample_at;
    own_move->sample_count = (uint16_t)sample_count;
    if (turn_new) {
        for (uint32_t index = 0; index < turn_count; index++) g_moves->turns[turn_at + index] = spec->turns[index];
        g_moves->turn_top += turn_count;
    }
    own_move->turn_at = (uint16_t)turn_at;
    own_move->turn_count = (uint16_t)turn_count;
    if (lunge_new) {
        copy_words(&g_moves->lunges[lunge_at], &spec->lunge, sizeof(spec->lunge));
        g_moves->lunge_top++;
    }
    own_move->lunge_at = lunge ? (uint8_t)lunge_at : MHFU_EM_NO_LUNGE;
    if (extra_new) {
        copy_words(&g_moves->extras[extra_at], spec->extras, extra_count * sizeof(mhfu_steer_t));
        g_moves->extra_top += extra_count;
    }
    own_move->extra_at = (uint8_t)extra_at;
    own_move->extra_count = (uint8_t)extra_count;
    own_move->along = spec->along;
    own_move->settles = spec->settles;
    own_move->speed_count = spec->speed_count;
    copy_words(own_move->speeds, spec->speeds, sizeof(spec->speeds));
    copy_words(own_move->slides, spec->slides, sizeof(spec->slides));
    own_move->stuck_main = spec->stuck_main;
    own_move->stuck_sub = spec->stuck_sub;
    own_move->stuck_mode = spec->stuck_mode;
    for (unsigned index = 0; index < sizeof(*next); index++)
        ((volatile uint8_t *)&own_move->next)[index] = ((const uint8_t *)next)[index];
    own_move->valid = 1;
    return 1;
}

/* slot's move rides the hub */
static bool on_hub(int slot)
{
    const volatile mhfu_move_t *move = &g_moves->moves[slot].move;
    return move->carrier_main == MHFU_MOVE_HUB_MAIN && move->carrier_sub == MHFU_MOVE_HUB_SUB;
}

extern "C" int mhfu_em_combo(int combo, int first, const mhfu_em_then_t *then)
{
    if (!g_moves || combo < 0 || combo >= MHFU_EM_COMBOS) return 0;
    if (!begins((uint32_t)first) || !plays(then) || (first != MHFU_EM_NO_MOVE && !on_hub(first))) {
        mhfu_log("[%s] combo %d: no hub move: %d or %d", OWNER, combo, first, (int)then->slot);
        return 0;
    }
    put(&g_moves->combos[combo].then, *then);
    g_moves->combos[combo].first = (uint8_t)first;
    return 1;
}

extern "C" int mhfu_em_play(uint32_t entity, int slot, int force)
{
    if (!g_moves || !g_installed || !entity) return 0;
    if (!holds((uint32_t)slot) && !combo_of((uint32_t)slot)) return 0;
    g_moves->req_ent = 0;
    g_moves->req_slot = (uint32_t)slot;
    g_moves->req_force = (uint32_t)(force != 0);
    g_moves->req_ent = entity;
    return 1;
}

extern "C" int mhfu_em_playing(void)
{
    const volatile mhfu_move_state_t *move_state = mhfu_move_state();
    if (!move_state || !(move_state->state == MHFU_MOVE_ENTERING || move_state->state == MHFU_MOVE_PLAYING)) return -1;
    return ours(move_state);
}

extern "C" const volatile mhfu_em_moves_t *mhfu_em_moves(void) { return g_moves; }

static float sqrt_approx(float value)
{
    /* the status is for logs; `sqrt.s` is one Allegrex instruction */
    if (!(value > 0)) return 0;
    return __builtin_sqrtf(value);
}

extern "C" void mhfu_em_status(mhfu_em_status_t *out)
{
    if (!out) return;
    for (unsigned word = 0; word < sizeof(*out) / 4; word++) ((uint32_t *)out)[word] = 0;
    if (!g_config) return;
    out->installed   = (uint32_t)g_installed;
    out->ai_ticks    = g_config->ai_ticks;
    out->act_enters  = g_config->act_enters;
    out->last_pair   = g_config->last_pair;
    if (const dwell_t *own = dwell_find(g_board->entity)) {
        out->frames = own->frames;
        out->dist   = sqrt_approx(bits_f32(own->distance_squared));
    }
    out->sub_hits    = g_config->sub_hits;
    out->sub_landed  = g_config->sub_landed;
    out->sub_last_in = g_config->sub_last_in;
    out->brain_fires = g_config->brain_fires;
    out->events_muted = g_config->muted;
    out->tip_pairs   = g_tail->count;
    out->tip_copies  = g_tail->copies;
    out->look_joints = g_look_joints;
    out->look_frames = g_look_frames;
    out->cut_waits   = g_tail->waits;
    out->req_pending = g_config->req_pending;
    out->req_done    = g_config->req_done;
    out->req_result  = g_config->req_result;
    out->own_enters  = g_config->own_enters;
    out->own_last    = g_config->own_last;
    out->ring_idx    = g_config->ring_idx;
    for (int index = 0; index < MHFU_EM_RING; index++)  out->ring[index] = g_config->ring[index];
    for (int index = 0; index < MHFU_EM_RULES; index++) { out->rule_fired[index] = g_config->rules[index].fired;
                                               out->rule_left[index]  = g_config->rules[index].left; }
    for (int index = 0; index < MHFU_EM_SUBS; index++)  out->sub_left[index] = g_config->subs[index].left;
    for (int index = 0; index < MHFU_EM_VARS; index++)  out->vars[index] = g_board->vars[index];
    out->broken = g_board->broken;
    out->sever_pct = g_gate_percent;
    out->gate_refused = g_gate_refused;
    out->natural_rage = g_natural;
}

/* --- the board --- */

extern "C" int mhfu_em_var(int index)
{
    return g_board && (unsigned)index < MHFU_EM_VARS ? g_board->vars[index] : 0;
}

extern "C" void mhfu_em_set_var(int index, int value)
{
    if (g_board && (unsigned)index < MHFU_EM_VARS) g_board->vars[index] = sat16(value);
}

extern "C" int mhfu_em_signal(int index)
{
    if (!g_board || (unsigned)index >= MHFU_EM_SIGNALS) return 0;
    g_board->signals[index] = 1;
    return 1;
}

extern "C" const volatile mhfu_em_board_t *mhfu_em_board(void) { return g_board; }

/* --- fatigue --- */

extern "C" int mhfu_em_fatigue(const mhfu_fatigue_cfg_t *config)
{
    if (!g_fatigue) return 0;
    if (!config) {
        const int was = g_fatigue->enabled != 0;
        fat_off();
        if (was) mhfu_log("[%s] fatigue off", OWNER);
        return 1;
    }
    if (const char *bad = fat_check(config)) {
        mhfu_log("[%s] fatigue refused: %s", OWNER, bad);
        return 0;
    }
    /* the same settings again change nothing, a monster's stamina included */
    const volatile uint32_t *live = (const volatile uint32_t *)&g_fatigue->cfg;
    const uint32_t *next = (const uint32_t *)config;
    int same = g_fatigue->enabled != 0;
    for (unsigned word = 0; same && word < sizeof(*config) / 4; word++) same = live[word] == next[word];
    if (same) return 1;
    g_fatigue->enabled = 0;                      /* off while we write, as a rule's LEFT */
    copy_words(&g_fatigue->cfg, config, sizeof(*config));
    fat_forget();
    g_fatigue->enabled = 1;
    mhfu_log("[%s] fatigue: max %d, starts %d/%d, tired %u frames, refill %d, %u pair cost(s)%s",
             OWNER, (int)config->max, (int)config->starts[0], (int)config->starts[1],
             (unsigned)config->tired_frames, (int)config->refill, (unsigned)config->pair_count,
             config->calm ? ", no anger while tired" : "");
    return 1;
}

extern "C" void mhfu_em_fatigue_status(mhfu_fatigue_status_t *out)
{
    if (!out) return;
    *out = mhfu_fatigue_status_t();
    if (!g_fatigue) return;
    out->armed = g_fatigue->enabled;
    out->stamina = g_fatigue->stamina;
    out->tired = g_fatigue->tired;
    out->left = g_fatigue->left;
    out->charges = g_fatigue->charges;
    out->spells = g_fatigue->spells;
    out->gauge = g_fatigue->gauge;
}

/* --- charge --- */

extern "C" int mhfu_em_charge(const mhfu_charge_cfg_t *config)
{
    if (!g_charge) return 0;
    if (!config) {
        const int was = g_charge->enabled != 0;
        chg_off();
        if (was) mhfu_log("[%s] charge off", OWNER);
        return 1;
    }
    if (const char *bad = chg_check(config)) {
        mhfu_log("[%s] charge refused: %s", OWNER, bad);
        return 0;
    }
    if (g_installed && !g_query_wrapped) {
        mhfu_log("[%s] charge refused: the species' query slot is not wrapped", OWNER);
        return 0;
    }
    /* the same settings again change nothing, the state included */
    const volatile uint32_t *live = (const volatile uint32_t *)&g_charge->cfg;
    const uint32_t *next = (const uint32_t *)config;
    int same = g_charge->enabled != 0;
    for (unsigned word = 0; same && word < sizeof(*config) / 4; word++) same = live[word] == next[word];
    if (same) return 1;
    g_charge->enabled = 0;                      /* off while we write, as a rule's LEFT */
    copy_words(&g_charge->cfg, config, sizeof(*config));
    chg_forget();
    g_charge->enabled = 1;
    mhfu_log("[%s] charge: transform slot %d, %u charge-up(s), chips %d/%d, cooldowns %u/%u, "
             "%u discharge pair(s)", OWNER,
             config->transform == MHFU_CHARGE_NO_SLOT ? -1 : (int)config->transform,
             (unsigned)config->up_count, (int)config->chip_gauge, (int)config->chip_durability,
             (unsigned)config->cooldown_up, (unsigned)config->cooldown_out, (unsigned)config->pair_count);
    return 1;
}

extern "C" void mhfu_em_charge_status(mhfu_charge_status_t *out)
{
    if (!out) return;
    *out = mhfu_charge_status_t();
    if (!g_charge) return;
    out->armed = g_charge->enabled;
    out->charged = g_charge->charged;
    out->gauge = g_charge->gauge;
    out->durability = g_charge->durability;
    out->cooldown = g_charge->cooldown;
    out->up_starts = g_charge->up_starts;
    out->transforms = g_charge->transforms;
    out->discharges = g_charge->discharges;
    out->hits = g_charge->hits;
    out->asked = g_charge->asked;
}

/* --- rage and the cut's gate --- */

extern "C" int mhfu_em_rage(int enabled)
{
    if (!g_board || !g_installed) return 0;
    g_board->rage = enabled ? MHFU_EM_RAGE_ON : MHFU_EM_RAGE_OFF;
    return 1;
}

extern "C" void mhfu_em_natural_rage(int enabled)
{
    g_natural = enabled != 0;
    g_threshold_pending = 1;
}

#ifndef MHFU_HOST
static int wrap_gate(void);
#endif

extern "C" int mhfu_em_sever_gate(int pct)
{
    if (!g_installed || pct < -1 || pct > 100) return 0;
#ifndef MHFU_HOST
    if (pct && !wrap_gate()) return 0;
#endif
    g_gate_percent = pct;
    mhfu_log("[%s] sever gate: %d", OWNER, pct);
    return 1;
}

/* ent is a big monster, so its species vtable may take the latch. In a quest that lists the
 * claimed number (own_species.h) only its monsters do, whatever spawns first. The vtable band alone passes
 * any species, a Popo's too, and the first spawn seen took the latch. A big monster is one of the
 * framework's species list (a port's host, which a swap may spawn under another target's record)
 * or of the quest's target groups that hold a monster. */
static int latches(uint32_t ent)
{
    const uint8_t species = mhfu_mem_read_u8(ent + MHFU_ENTITY_SPECIES);
    if (mhfu_own_species_listed()) return species == MHFU_OWN_SPECIES;
    if (mhfu_entity_is_bigmonster(ent)) return 1;
    for (uint32_t group = 0; group < MHFU_QUEST_TARGETS_COUNT; group++) {
        const uint32_t target_address = MHFU_QUEST_SINGLETON + MHFU_QUEST_TARGETS + group * MHFU_QUEST_TARGET_SIZE;
        if ((int8_t)mhfu_mem_read_u8(target_address + MHFU_QUEST_TARGET_COUNT) <= 0) continue;
        if ((mhfu_mem_read_u32(target_address + MHFU_QUEST_TARGET_EM_ID) & 0xFF) == species) return 1;
    }
    return 0;
}

/* 1 for a big monster's vtable, a claimed number's copy by the one it stands for. Every species
 * entity vtable lies in the band: a corrupt pointer never makes us write elsewhere. */
static int in_band(uint32_t vtable)
{
    const uint32_t stands_for = mhfu_own_species_class(vtable);
    return stands_for >= MHFU_VTABLE_BAND && stands_for < MHFU_VTABLE_BAND_END;
}

static uint32_t g_skipped[8];   /* a bit a species left unwrapped, this quest's */

/* 1 the first time species is left unwrapped in a quest. */
static int first_skip(uint8_t species)
{
    const uint32_t bit = 1u << (species & 31);
    if (g_skipped[species >> 5] & bit) return 0;
    g_skipped[species >> 5] |= bit;
    return 1;
}

/* A new quest: no move is ours and the board belongs to no monster yet. */
static void quest_reset(void)
{
    g_moves->tag_slot = MHFU_EM_NO_MOVE;
    fat_off();
    chg_off();
    board_reset(0);
}

/* --- the reaction replacement: one entry, owned by the move player (move.cpp) ---------- */

extern "C" void mhfu_em_react(uint32_t entity, uint8_t main_state, uint32_t sub_mask,
                              uint16_t gate, uint8_t parts, uint8_t to_main, uint8_t to_sub)
{
    if (!g_config) return;
    g_config->react_ent = 0;                          /* off while we write */
    g_config->react_main = main_state;
    g_config->react_mask = sub_mask;
    g_config->react_gate = gate;
    g_config->react_parts = parts;
    g_config->react_to_main = to_main;
    g_config->react_to_sub = to_sub;
    g_config->react_ent = entity;
}

extern "C" uint32_t mhfu_em_react_hits(uint32_t *last)
{
    if (!g_config) return 0;
    if (last) *last = g_config->react_last;
    return g_config->react_hits;
}

/* ------------------------------------------------------------ latch */
#ifndef MHFU_HOST

static emv_inputs_t g_inputs;   /* what the rows' builders read (em_vhook_stubs.cpp) */

/* Row id's slot of the latched vtable, pointed at the stub its builder builds at `at`. */
static mhfu_hook_rc_t claim_slot(mhfu_hook_id_t id, uint32_t vtable, uint32_t *at, int cap)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .base = vtable, .at = at, .cap = cap,
                                       .inputs = &g_inputs};
    return mhfu_hook_install(id, &target);
}

/* What row id's slot of vtable holds. */
static uint32_t slot_value(mhfu_hook_id_t id, uint32_t vtable)
{
    return mhfu_mem_read_u32(mhfu_hook_address(id, vtable));
}

/* The tip's and the look's seam, rebuilt in place for this species' brain; without it em_vhook runs
 * on and they refuse. */
static void wrap_brain(uint32_t vtable)
{
    const uint32_t orig = slot_value(MHFU_HOOK_EM_BRAIN, vtable);
    g_tail->count = 0;
    g_tail->vtable = vtable;
    const mhfu_hook_target_t target = {.owner = OWNER, .post = posed_post, .base = vtable,
                                       .at = g_stub_brain, .cap = MHFU_WRAP_WORDS};
    const mhfu_hook_rc_t status = mhfu_hook_install(MHFU_HOOK_EM_BRAIN, &target);
    g_brain_wrapped = status == MHFU_HOOK_OK;
    mhfu_log("[%s] brain 0x%08X -> 0x%08X: rc=%d%s", OWNER, (unsigned)orig,
             (unsigned)(uintptr_t)g_stub_brain, (int)status, g_brain_wrapped ? "" : ", no tail tip, no look");
}

static int g_gate_wrapped;

/* The species' query slot, wrapped for the charge helper: a vtable swap, claimed with the rest. It
 * is not needed for the rest, so a failure is logged and mhfu_em_charge refuses. */
static void wrap_query(uint32_t vtable)
{
    g_original_query = slot_value(MHFU_HOOK_EM_QUERY, vtable);
    if (!g_original_query) {
        mhfu_log("[%s] query slot empty, no charge", OWNER);
        return;
    }
    const mhfu_hook_rc_t status = claim_slot(MHFU_HOOK_EM_QUERY, vtable, g_stub_query, STUB_QRY_INSNS);
    g_query_wrapped = status == MHFU_HOOK_OK;
    mhfu_log("[%s] query 0x%08X -> 0x%08X: rc=%d%s", OWNER, (unsigned)g_original_query,
             (unsigned)(uintptr_t)g_stub_query, (int)status, g_query_wrapped ? "" : ", no charge");
}

/* The cut's gate of this species, wrapped on the first percent; a vtable swap, claimed with the
 * rest and restored with them. 0 when it cannot be. */
static int wrap_gate(void)
{
    if (g_gate_wrapped) return 1;
    const uint32_t orig = slot_value(MHFU_HOOK_EM_CUT_GATE, g_vtable);
    g_original_gate = orig;
    if (!orig) {
        mhfu_log("[%s] cut gate slot empty, no sever gate", OWNER);
        return 0;
    }
    const mhfu_hook_target_t target = {.owner = OWNER, .call = (uint32_t)(uintptr_t)gate_call,
                                       .base = g_vtable, .at = g_stub_gate,
                                       .cap = MHFU_WRAP_WORDS};
    const mhfu_hook_rc_t status = mhfu_hook_install(MHFU_HOOK_EM_CUT_GATE, &target);
    g_gate_wrapped = status == MHFU_HOOK_OK;
    mhfu_log("[%s] cut gate 0x%08X -> 0x%08X: rc=%d%s", OWNER, (unsigned)orig,
             (unsigned)(uintptr_t)g_stub_gate, (int)status, g_gate_wrapped ? "" : ", no sever gate");
    return g_gate_wrapped;
}

static void install_for(uint32_t entity)
{
    if (g_installed || !entity) return;
    if (!latches(entity)) {
        const uint8_t species = mhfu_mem_read_u8(entity + MHFU_ENTITY_SPECIES);
        if (!first_skip(species)) return;
        if (mhfu_own_species_listed() && mhfu_entity_is_bigmonster(entity))
            mhfu_log("[%s] species 0x%02X left alone: the quest lists 0x%02X", OWNER, species,
                     (unsigned)MHFU_OWN_SPECIES);
        else
            mhfu_log("[%s] entity 0x%08X species 0x%02X is no target of the quest - skipping",
                     OWNER, (unsigned)entity, species);
        return;
    }
    if (alloc_block() < 0) return;
    uint32_t vtable = mhfu_mem_read_u32(entity);
    if (!in_band(vtable)) {
        mhfu_log("[%s] entity 0x%08X vtable 0x%08X outside the species band "
                 "- not a big monster, skipping", OWNER,
                 (unsigned)entity, (unsigned)vtable);
        return;
    }
    g_vtable  = vtable;
    const uint32_t original_ai    = slot_value(MHFU_HOOK_EM_AI_STEP, vtable);
    const uint32_t original_act   = slot_value(MHFU_HOOK_EM_ENTER_ACTION, vtable);
    const uint32_t original_event = slot_value(MHFU_HOOK_EM_ANIM_EVENTS, vtable);

    cfg_reset_live();
    emv_build_ret_stub(g_stub_return);   /* the stubs' shared no-op callee; the builds flush it */
    g_stub_return[2] = MIPS_NOP; g_stub_return[3] = MIPS_NOP;
    g_inputs.config = (uint32_t)(uintptr_t)g_config;
    g_inputs.return_stub = (uint32_t)(uintptr_t)g_stub_return;
    g_inputs.brain = (uint32_t)(uintptr_t)brain;
    g_inputs.moves = (uint32_t)(uintptr_t)g_moves;
    g_inputs.charge = (uint32_t)(uintptr_t)g_charge;

    /* data writes, not code patches: they take outside the JIT-cold window */
    mhfu_hook_rc_t hook_result = claim_slot(MHFU_HOOK_EM_AI_STEP, vtable, g_stub_ai, STUB_AI_INSNS);
    if (hook_result == MHFU_HOOK_OK)
        hook_result = claim_slot(MHFU_HOOK_EM_ENTER_ACTION, vtable, g_stub_act, STUB_ACT_INSNS);
    if (hook_result == MHFU_HOOK_OK)
        hook_result = claim_slot(MHFU_HOOK_EM_ANIM_EVENTS, vtable, g_stub_event, STUB_EVT_INSNS);
    if (hook_result != MHFU_HOOK_OK) {
        mhfu_hook_release(OWNER);
        mhfu_log("[%s] vtable 0x%08X: slot claim failed (rc=%d), not installed",
                 OWNER, (unsigned)vtable, (int)hook_result);
        return;
    }
    g_installed = 1;

    mhfu_log("[%s] vtable 0x%08X: slot29 0x%08X -> 0x%08X, slot32 0x%08X -> 0x%08X, "
             "slot30 0x%08X -> 0x%08X", OWNER, (unsigned)vtable, (unsigned)original_ai,
             (unsigned)(uintptr_t)g_stub_ai, (unsigned)original_act,
             (unsigned)(uintptr_t)g_stub_act, (unsigned)original_event,
             (unsigned)(uintptr_t)g_stub_event);
    wrap_brain(vtable);
    wrap_query(vtable);
}

static void uninstall(void)
{
    if (!g_installed) return;
    mhfu_hook_release(OWNER);
    g_installed = 0;
    g_brain_wrapped = 0;
    g_gate_wrapped = 0;
    g_query_wrapped = 0;
    g_tail->count = 0;
    g_look_joints = 0;
    g_config->step_fn = 0;
    mhfu_em_clear();
    mhfu_log("[%s] restored vtable 0x%08X (ai_ticks=%u act_enters=%u sub %u/%u "
             "req %u own %u brain %u tip %u cut %u)", OWNER, (unsigned)g_vtable,
             (unsigned)g_config->ai_ticks, (unsigned)g_config->act_enters,
             (unsigned)g_config->sub_hits, (unsigned)g_config->sub_landed,
             (unsigned)g_config->req_done, (unsigned)g_config->own_enters,
             (unsigned)g_config->brain_fires, (unsigned)g_tail->copies, (unsigned)g_tail->waits);
}

static void on_spawn(const mhfu_monster_spawn_ctx_t *ctx)
{
    if (!ctx) return;
    install_for(ctx->entity_ptr);
    /* the board is the spawned monster's from now, so a spawn handler that runs after this one
     * can set its counters; two monsters of the species share it, each keeps its own dwell */
    if (g_installed && mhfu_mem_read_u32(ctx->entity_ptr) == g_vtable) {
        board_reset(ctx->entity_ptr);
        if (dwell_t *own = dwell_find(ctx->entity_ptr)) *own = dwell_t{};   /* a reused address */
    }
}

static void on_quest(const mhfu_event_ctx_t *ctx)
{
    (void)ctx;
    /* a new quest may load another species' overlay, so the saved slots no
     * longer describe resident code: drop the hook and everything declared for
     * the old monster, and re-latch on the next big-monster spawn */
    uninstall();
    memset(g_skipped, 0, sizeof g_skipped);
    g_config->ai_ticks = g_config->act_enters = 0;
    g_config->sub_hits = g_config->sub_landed = g_config->brain_fires = 0;
    g_config->muted = 0;
    g_config->req_done = 0;
    g_config->own_enters = g_config->own_last = 0;
    quest_reset();
}

extern "C" int mhfu_em_init(void)
{
    if (alloc_block() < 0 || alloc_moves() < 0) return -1;
    rage_reset();
    g_config->patch_off = MHFU_ENTITY_ACTION_BUDGET;
    g_config->patch_value = 900;
    g_config->want_main = 0xFF;      /* matches nothing: nothing arms the budget override */
    g_config->want_sub  = 0xFF;
    g_config->canary    = CFG_CANARY_VAL;
    if (mhfu_on_monster_spawned(on_spawn, 0, OWNER) != MHFU_HOOK_OK ||
        mhfu_on_quest_beginning(on_quest, 0, OWNER) != MHFU_HOOK_OK) {
        mhfu_event_release(OWNER);
        mhfu_log("[%s] event registration failed", OWNER);
        return -1;
    }
    mhfu_log("[%s] ready; cfg @0x%08X, stubs @0x%08X / 0x%08X", OWNER,
             (unsigned)(uintptr_t)g_config,
             (unsigned)(uintptr_t)g_stub_ai, (unsigned)(uintptr_t)g_stub_act);
    mhfu_move_init();
    return 0;
}
#else
/* host tests: the blocks in static memory, a monster wrapped, and the slot-29 stub's order in
 * C: the brain (the request first), the C step, then the pair history. */
static uint32_t g_host_block[(BLOCK_BYTES + 64) / 4];
static uint32_t g_host_moves[(sizeof(mhfu_em_moves_t) + 64) / 4];

extern "C" int mhfu_em_init(void)
{
    place_block((uint8_t *)g_host_block);
    place_moves(g_host_moves);
    g_installed = 1;
    g_brain_wrapped = 1;
    g_look_joints = 0;
    g_look_frames = 0;
    g_query_wrapped = 1;
    g_host_step = 0;
    rage_reset();
    mhfu_move_init();
    return 0;
}

/* install_for's gate on a spawned entity */
extern "C" int mhfu_em_host_latches(uint32_t ent) { return latches(ent); }

/* install_for's gate on the vtable, and whether a species left unwrapped is told */
extern "C" int mhfu_em_host_in_band(uint32_t vtable) { return in_band(vtable); }
extern "C" int mhfu_em_host_first_skip(uint8_t species) { return first_skip(species); }

/* the species vtable latched, as install_for's */
extern "C" void mhfu_em_host_latch(uint32_t vtable) { g_tail->vtable = vtable; }

/* the species' gate slot as its wrapper runs it: gate_call, calling mhfu_host_gate for the original */
extern "C" uint32_t mhfu_em_host_gate(uint32_t ent) { return gate_call(ent); }

/* the species' query slot as its stub runs it: the table for the charge block's monster, 0 for
 * the species' own (the game_task default) and for an arg past the table */
extern "C" uint32_t mhfu_em_host_query(uint32_t ent, uint32_t arg)
{
    const int own = g_charge->entity && g_charge->entity == ent;
    if (own) g_charge->asked = g_charge->asked + 1;
    return own && arg < MHFU_CHARGE_ANSWERS_N ? g_charge->answers[arg] : 0;
}

/* the monster spawned, as on_spawn's */
extern "C" void mhfu_em_host_spawn(uint32_t ent) { board_reset(ent); }

/* the brain slot as its wrapper runs it: the species brain (em_host.cpp), then posed() */
extern "C" void mhfu_host_brain(uint32_t ent);
extern "C" void mhfu_em_host_brain(uint32_t ent)
{
    mhfu_host_brain(ent);
    posed(ent);
}

extern "C" uint32_t mhfu_em_host_frame(uint32_t ent)
{
    g_config->ai_ticks++;
    brain(ent);
    uint32_t skip = g_host_step ? g_host_step(ent) : 0;
    g_config->prev2_pair = g_config->prev_pair;
    g_config->prev_pair = pair_of(ent);
    return skip;
}

extern "C" void mhfu_em_host_quest(void)
{
    mhfu_em_clear();
    quest_reset();
}

/* the engine's reaction entering (main, sub) mode 2 through the slot-32 stub's replacement,
 * modelled (test_em_vhook_stubs.py runs the stub itself) */
extern "C" void mhfu_em_host_reaction(uint32_t ent, uint8_t main_state, uint8_t sub)
{
    em_vhook_cfg_t *config = g_config;
    uint8_t gate = mhfu_mem_read_u8(ent + (config->react_gate & 0x7FF));
    if (config->react_ent == ent && main_state == config->react_main && sub < 32
        && ((config->react_mask >> sub) & 1) && (gate & config->react_parts)) {
        config->react_hits++;
        config->react_last = (2u << 16) | ((uint32_t)main_state << 8) | sub;
        main_state = config->react_to_main;
        sub = config->react_to_sub;
    }
    enter(ent, main_state, sub, 2);
}
#endif
