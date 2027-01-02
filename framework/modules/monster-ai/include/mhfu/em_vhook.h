/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* em_vhook: the core wraps slots of the spawned big monster's species vtable,
 * MONSTER_VTABLE.ENTER_ACTION (provisions a behaviour pair), .AI_STEP (every frame), .ANIM_EVENTS,
 * .QUERY (the AI script's switch_query) and OBJ_VTABLE.BRAIN (the tail tip, the look).
 *
 *   substitution  the engine's (main, id) is rewritten before enter-action runs, so our
 *                 pair is provisioned like a native one;
 *   request       a pair entered on the game thread in the next AI frame, through
 *                 MHFU_ENTER_ACTION;
 *   rules         a 30 Hz brain in C: "in pair P (or own move M) for >= N frames, or on a
 *                 monster event or a Lua signal, the target's distance in [lo, hi), receding or
 *                 closing, every condition holding -> enter (main, sub, mode) or play own move
 *                 M', and change counters", with cooldown and budget; a rule on the flinch plays
 *                 its move in place of the host's reaction;
 *   board         the counters, signals and broken parts the rules and Lua share for the
 *                 wrapped species' monster (mhfu_em_var, mhfu_em_signal);
 *   rage          the enrage and calm effects and Lua's mhfu_em_rage, applied by the brain; the
 *                 species' own anger switched off (mhfu_em_natural_rage);
 *   sever gate    the tail cut's gate, OBJ_VTABLE.CUT_GATE, refused above an HP percent
 *                 (mhfu_em_sever_gate);
 *   own moves     a port's moves by slot, played by the move player (mhfu/move.h) when asked,
 *                 by a rule, or after the move before them;
 *   fatigue       a stamina for the board's monster, charged per pair entered and own move
 *                 started, shown to the AI script as gauge A low (mhfu/fatigue.h);
 *   charge        a gauge, a charged state and a cooldown for the board's monster, moved by
 *                 charge-up own moves, hits and a transform own move, answered to the AI script's
 *                 switch_query (mhfu/charge.h);
 *   step          a C function on every AI frame, on the game thread, before the host step;
 *   tail tip      a port's tip joints posed from carriers of the live tail until the drop;
 *   look          a port's neck turned toward its target while certain clips play.
 *
 * The tail cut runs to its drop first: while an entity is in em75's cut pair (4,4) with
 * ENTITY.SEVERED and the drop (ENTITY.FLAGS 0x4000, then (4,15)) still to come, requests, plays,
 * an own move's start and the rules wait, and events seen meanwhile reach the rules after it.
 *
 * Every call only writes the config block the stubs read, so it is safe from any thread,
 * and a no-op returning 0 while no vtable is wrapped. */
#ifndef MHFU_EM_VHOOK_H
#define MHFU_EM_VHOOK_H

#include <stdint.h>

#include "addresses.gen.h"
#include "mhfu/move.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MHFU_EM_SUBS    4    /* substitution entries */
#define MHFU_EM_RULES   MHFU_EM_CFG_RULES_COUNT        /* brain rules */
#define MHFU_EM_CONDS   MHFU_EM_RULE_CONDS_COUNT       /* conditions a rule holds */
#define MHFU_EM_EFFECTS MHFU_EM_RULE_EFFECTS_COUNT     /* effects a rule applies */
#define MHFU_EM_VARS    MHFU_EM_BOARD_VARS_COUNT       /* counters on the board */
#define MHFU_EM_SIGNALS MHFU_EM_BOARD_SIGNALS_COUNT    /* signals Lua raises */
#define MHFU_EM_RING    8    /* last enter-action dispatches kept */

#define MHFU_EM_SUB_ANY   0xFEu        /* any sub state; 0xFF is the never-matching idle value */
#define MHFU_EM_ANY_PART  0xFFu        /* mhfu_em_rule_t.part: any part */
#define MHFU_EM_UNLIMITED 0xFFFFFFFFu  /* a fire budget that never runs out */

/* mhfu_em_rule_t.flags */
#define MHFU_EM_RULE_RECEDING 0x01   /* only while the distance grows */
#define MHFU_EM_RULE_CLOSING  0x02   /* only while the distance shrinks */
#define MHFU_EM_RULE_NO_PLAY  0x04   /* plays nothing: applies its effects, before the rules that play */

/* struct EM_OP: a condition or effect. op is MHFU_EM_COND_* or MHFU_EM_EFFECT_* (index + 1), 0
 * none; arg a part (broken), a side mask (side) or a board var; value a percent or a number. */
typedef struct {
    uint8_t  op;
    uint8_t  arg;
    int16_t  value;
} mhfu_em_op_t;

typedef struct {
    uint8_t  from_mask;    /* bit k set: may fire from main state k */
    uint8_t  from_sub;     /* exact sub, or MHFU_EM_SUB_ANY */
    uint8_t  to_main, to_sub, mode;
    uint8_t  flags;        /* MHFU_EM_RULE_* */
    uint8_t  from_move;    /* own move slot + 1: fires while it plays, its AI frames the dwell;
                            * 0: from the pair, which waits while any move plays */
    uint8_t  play_move;    /* own move slot + 1 played instead of entering (to_main, to_sub) */
    uint32_t min_frames;   /* the pair (or own move) must have stood this long */
    float    dist_lo, dist_hi;   /* the target's XZ distance window [lo, hi) (mhfu_move_target_pos) */
    uint32_t cooldown;     /* frames between two fires */
    uint32_t count;        /* fires allowed; MHFU_EM_UNLIMITED for a standing rule */
    uint8_t  on;           /* MHFU_MONSTER_*: fires in the AI frame the event is seen, from_* and
                            * the distance still gating; MHFU_MONSTER_FLINCH plays its own move
                            * in place of the host's reaction; 0 none */
    uint8_t  part;         /* FLINCH, PART_BROKEN: only that part's; MHFU_EM_ANY_PART */
    uint8_t  force;        /* 1: play_move starts while the monster's notice runs (MOVE.FORCE) */
    uint8_t  signal;       /* board signal + 1 (mhfu_em_signal) that fires it, like `on`; 0 none */
    mhfu_em_op_t conds[MHFU_EM_CONDS];      /* all must hold; a chance is rolled last */
    mhfu_em_op_t effects[MHFU_EM_EFFECTS];  /* applied each time it fires */
} mhfu_em_rule_t;

typedef struct {
    uint32_t installed;
    uint32_t ai_ticks, act_enters, last_pair;
    uint32_t frames;             /* AI frames the board's monster's pair has stood */
    float    dist;               /* the board's monster's XZ distance to its target */
    uint32_t sub_hits, sub_landed, sub_last_in;
    uint32_t brain_fires;
    uint32_t req_pending, req_done, req_result;
    uint32_t ring_idx;
    uint32_t ring[MHFU_EM_RING];  /* (subst<<24)|(mode<<16)|(main<<8)|sub, oldest at ring_idx+1 */
    uint32_t rule_fired[MHFU_EM_RULES];
    uint32_t rule_left[MHFU_EM_RULES];
    uint32_t sub_left[MHFU_EM_SUBS];
    uint32_t events_muted;       /* animation-event steps skipped (mhfu_em_mute_events) */
    uint32_t tip_pairs;          /* the tail tip's pairs in force (mhfu_em_tip) */
    uint32_t tip_copies;         /* frames the tip was posed */
    uint32_t look_joints;        /* the look's joints in force (mhfu_em_look) */
    uint32_t look_frames;        /* frames it turned a neck */
    uint32_t cut_waits;          /* AI frames the cut held what we start */
    int32_t  vars[MHFU_EM_VARS]; /* the board's counters */
    uint32_t broken;             /* the board's BROKEN: bit k, part k broke */
    int32_t  sever_pct;          /* mhfu_em_sever_gate's percent, 0 off, -1 no cut */
    uint32_t gate_refused;       /* tail cuts the gate refused */
    uint32_t natural_rage;       /* mhfu_em_natural_rage */
    uint32_t own_enters;         /* AI script enters of MHFU_OWN_MOVE_MAIN and MHFU_OWN_COMBO_MAIN,
                                  * whether the slot held a move or not */
    uint32_t own_last;           /* slot or combo id + 1 of the last filed, 0 none */
} mhfu_em_status_t;

/* 1 while a big monster's vtable is wrapped (from its spawn to the next quest_beginning). In a
 * quest listing a claimed number (own_species.h) only its monsters are, and raise the events. */
int  mhfu_em_installed(void);

/* Entry slot (0..MHFU_EM_SUBS-1): an enter-action whose main is in from_mask and whose id is
 * from_sub (or any) is entered as (to_main, to_sub) instead, count times; 0 clears it. */
void mhfu_em_substitute(int slot, uint8_t from_mask, uint8_t from_sub,
                        uint8_t to_main, uint8_t to_sub, uint32_t count);

/* Enter (main, sub, mode) on the next AI frame; 0 while nothing is wrapped. */
int  mhfu_em_request(uint8_t main_state, uint8_t sub_state, uint8_t mode);

/* Rule slot (0..MHFU_EM_RULES-1); NULL clears it, and so does a rule that cannot hold: no trigger
 * (from_*, on or signal), an unknown op, a board index out of range. Each AI frame, whatever else
 * it does, first every rule with MHFU_EM_RULE_NO_PLAY that holds applies its effects, wherever it
 * sits in slot order; then at most one rule that plays fires, the first in slot order that holds,
 * seeing the counters as that left them. While a rule on the flinch that plays is
 * installed, the brain owns the reaction replacement: a flinch of a part a rule
 * takes, in a frame its gates and conditions hold, enters its move's carrier instead, and the
 * move plays from the next AI frame (all such rules share the first's carrier). A no-play rule on
 * the flinch never replaces it. A rule has one trigger of `on` and `signal`. */
void mhfu_em_rule(int slot, const mhfu_em_rule_t *rule);

/* fn(entity) runs at each AI step of the wrapped species, on the game thread, before the host
 * step; nonzero skips the host step this frame. One step at a time; 0 clears it, and so does
 * the quest's end. */
typedef uint32_t (*mhfu_em_step_fn)(uint32_t entity);
void mhfu_em_step(mhfu_em_step_fn callback);

/* The animation events (MONSTER_VTABLE.ANIM_EVENTS: the playing entry's attacks, effects and
 * sounds at clip frames) of entity are skipped until this is called again; 0 skips none. */
void mhfu_em_mute_events(uint32_t entity);

/* Drop every substitution, rule and pending request. */
void mhfu_em_clear(void);

void mhfu_em_status(mhfu_em_status_t *out);

/* --- the tail tip ----------------------------------------------------------------------------
 * After the species brain (its POSE_UPDATE and ATTACH) and before the draw, each pair's
 * JOINT.POSE is copied from its carrier joint into its joint, on every entity of the wrapped
 * species, until TAIL_DROP sets ENTITY.FLAGS 0x4000; from then on the game's dropped tail poses
 * the chain. */
#define MHFU_EM_TIP_MAX 8

/* pairs[i] = {joint, carrier}; count 0 clears. 0 while nothing is wrapped or count is over
 * MHFU_EM_TIP_MAX. Dropped with the wrap at the quest's end. */
int  mhfu_em_tip(const uint8_t (*pairs)[2], int count);

/* --- the look --------------------------------------------------------------------------------
 * MHP3rd's: while a clip of `clips` plays and the monster is in combat, its neck turns toward its
 * target, else back. The bearing from the first joint's place, less the yaw, is shared out by
 * `reach` and held to it; each joint turns about the vertical through itself, with every joint on
 * it, in the draw (JOINT.POSE) and in the hit volumes (JOINT.WORLD) alike. After the species brain,
 * on every entity of the wrapped species. */
typedef struct {
    uint8_t  joint, end;   /* the joint; what hangs on it are the joints up to `end` */
    uint16_t reach;        /* the most it turns, YAW units */
} mhfu_em_neck_t;

typedef struct {
    uint32_t input;        /* the clip as ENTITY.ANIM_INPUT[0] has it */
    float    rate;         /* the share of its reach a joint turns by a frame, 0..1 */
} mhfu_em_look_clip_t;

typedef struct {
    uint32_t joint_count, clip_count;
    mhfu_em_neck_t      joints[MHFU_EM_LOOK_JOINTS];   /* the lowest first */
    mhfu_em_look_clip_t clips[MHFU_EM_LOOK_CLIPS];
} mhfu_em_look_t;

/* NULL turns it off. 0 while nothing is wrapped or for a look it cannot run, logged. Dropped with
 * the wrap at the quest's end. */
int  mhfu_em_look(const mhfu_em_look_t *wanted);

/* --- own moves ------------------------------------------------------------------------------
 * A port's own moves, by slot, in partition memory. The brain, in C on the wrapped AI step, plays
 * one through the move player that same AI frame: one asked for (mhfu_em_play), else the AFTER of
 * one of ours that ended on its clip, its length, its stop or a wall (forced as that one was),
 * else a rule's. An AFTER on the same carrier plays in the AI frame its move ends, before the host
 * step, the carrier not entered again (mhfu_em_chain). Otherwise a slot with an AFTER ends into its
 * carrier (its back pair) with the AI script's wake cleared (MOVE.HOLD_SCRIPT), so the host brain
 * does not cut in before the next. A slot's FORCE is the call's, never the slot's.
 *
 * An AI script plays a slot too: `enter MHFU_OWN_MOVE_MAIN k 0`. The slot-32 stub enters the slot's
 * carrier (em75's hub (0,2) for an empty slot) in place of the main the game has no table for, and
 * files the same forced request mhfu_em_play does; the brain plays the move at the next AI step.
 * `enter MHFU_OWN_COMBO_MAIN k 0` plays combo k (mhfu_em_combo): the stub enters the hub and files
 * the id MHFU_EM_COMBO_ID + k, and the brain plays the combo's first move; its THEN follows that
 * move's chain in place. The script's next pair waits for the carrier's hand-back, as
 * after a native pair: the wake the hub raises inside the run is cleared by the script's tick after
 * it, and the move player clears the one its own entry of the hub raises.
 * mhfu_em_status_t.own_enters counts these enters, own_last gives the slot or id + 1 of the last
 * that was filed. */
#define MHFU_EM_MOVES   MHFU_OWN_MOVES
#define MHFU_EM_NO_MOVE 0xFFu
#define MHFU_EM_NO_LUNGE 0xFFu   /* mhfu_em_own_t.lunge_at: no lunge */
/* The pools' sizes, MHFU_EM_KEYS, _SAMPLES, _TURNS, _LUNGES and _EXTRAS, are consts in
 * addresses.toml. */

/* struct EM_THEN in addresses.toml; MHFU_EM_NO_MOVE: none */
typedef struct {
    uint8_t slot, right, ahead, within;
} mhfu_em_then_t;

/* struct EM_COMBO in addresses.toml: the move `first` played on em75's hub and then `then` in
 * place, without a first `then` alone; then.slot 0xFF: none registered */
typedef struct {
    uint8_t first;
    mhfu_em_then_t then;
} mhfu_em_combo_t;

/* What follows a move (EM_OWN.AFTER and HAND in addresses.toml) */
typedef struct {
    mhfu_em_then_t after;
    uint8_t hand[MHFU_EM_OWN_HAND_COUNT];    /* the next move's blend by the angle left; 0: its own */
} mhfu_em_next_t;

/* struct EM_OWN in addresses.toml */
typedef struct {
    mhfu_move_t  move;
    mhfu_steer_t steer;
    uint16_t key_at, key_count;              /* its turn keys in mhfu_em_moves_t.keys */
    uint16_t sample_at, sample_count;        /* its travel samples in mhfu_em_moves_t.samples */
    uint16_t turn_at, turn_count;            /* its code turn in mhfu_em_moves_t.turns */
    uint8_t  stuck_main, stuck_sub, stuck_mode;
    mhfu_em_next_t next;
    uint8_t  lunge_at;                       /* its lunge in mhfu_em_moves_t.lunges, or NO_LUNGE */
    uint8_t  along;
    uint8_t  extra_at, extra_count;          /* its extra turns in mhfu_em_moves_t.extras */
    uint8_t  speed_count;
    uint8_t  settles;
    uint8_t  valid;
    alignas(4) mhfu_steer_speed_t speeds[MHFU_STEER_SPEEDS];   /* copied by words */
    mhfu_steer_slide_t slides[MHFU_STEER_SLIDES];
} mhfu_em_own_t;

/* struct EM_MOVES in addresses.toml */
typedef struct {
    uint32_t magic;
    uint32_t req_ent, req_slot;              /* a play asked for, taken at req_ent's AI step */
    uint32_t tag_slot, tag_started;          /* the slot of the move player's move, if ours */
    uint32_t plays, chained;
    uint32_t key_top, sample_top, lunge_top; /* pool entries in use */
    uint32_t turn_top, extra_top;
    mhfu_em_then_t tag_then;                 /* the combo's THEN, else none */
    uint32_t req_force;                      /* REQ_SLOT starts while the notice runs */
    mhfu_em_own_t moves[MHFU_EM_MOVES];
    mhfu_em_combo_t combos[MHFU_EM_COMBOS];
    uint16_t keys[MHFU_EM_KEYS];
    mhfu_travel_sample_t samples[MHFU_EM_SAMPLES];
    mhfu_steer_lunge_t lunges[MHFU_EM_LUNGES];
    int16_t      turns[MHFU_EM_TURNS];
    mhfu_steer_t extras[MHFU_EM_EXTRAS];
    mhfu_steer_spec_t scratch;               /* the steering handed to the move player */
} mhfu_em_moves_t;

/* Empties every slot and the pools: turn keys, travel samples, lunges, code turns. */
void mhfu_em_moves_clear(void);
/* Slot `slot` plays `move`, steered by `spec`, and `next` follows it. Its keys, travel
 * samples, code turn and lunge are copied into the pools unless a pool holds that run already,
 * anywhere, value for value (a lunge byte for byte): then the slot points there. 0 for a bad slot
 * or no room left in a pool for what is new. */
int  mhfu_em_move(int slot, const mhfu_move_t *move, const mhfu_steer_spec_t *spec,
                  const mhfu_em_next_t *next);
/* Combo `combo` (0..MHFU_EM_COMBOS-1): an enter of it plays slot `first` on the hub, then `then` in
 * place, as the AFTER of a move is (mhfu_em_chain), once `first` ends; with MHFU_EM_NO_MOVE for
 * `first` it plays `then` at once, chosen where the monster stands. 0 for a number that is no
 * combo's, a slot with no move, or a `first` that does not ride the hub; the check is here, where
 * a port registers, and the enter-action stub never trusts an id. Taken in place of `first`'s
 * AFTER, if it has one, and only by this play: any other play, a reaction, a stop or a
 * replacement of `first` drops it. Cleared by mhfu_em_moves_clear. */
int  mhfu_em_combo(int combo, int first, const mhfu_em_then_t *then);
/* Plays slot (or combo MHFU_EM_COMBO_ID + k) on entity at its next AI step, forced past the notice wait
 * (MOVE.FORCE) or not; 0 while nothing is wrapped or the slot is empty or the combo none. */
int  mhfu_em_play(uint32_t entity, int slot, int force);
/* The slot of the move the move player runs (entering or playing), if it came from here; -1. */
int  mhfu_em_playing(void);
/* The move player's step ended and asks for the successor in place: the playing slot's AFTER into
 * *move and *steer (the registry's scratch), its blend by the slot's HAND and the angle to the
 * target, and *settle what it does in each AI frame of that blend, taken and counted as a play,
 * when it rides the same carrier and the move has no back pair of its own; else 0, and the carrier
 * is entered and the brain plays the AFTER once the move ends into it. With `walked` the walk is
 * over and the moves that would go on with it are left out: -1 when the pair ends with them. The
 * one place a successor is chosen. */
int  mhfu_em_chain(uint32_t entity, int walked, mhfu_move_t *move, const mhfu_steer_spec_t **steer,
                   mhfu_steer_settle_t *settle);
/* The registry, or 0 before the framework's init. */
const volatile mhfu_em_moves_t *mhfu_em_moves(void);

/* --- the board ---------------------------------------------------------------------------------
 * Counters and signals the rules and Lua share for the wrapped species' monster. It resets when a
 * monster of the species spawns (so a spawn handler may set it) and with the quest, and the first
 * monster to take an AI step owns an unclaimed one: counters 0, signals 0, broken parts 0, the
 * chance's generator reseeded. Two monsters of the species share it, as they share the dwell.
 * Rules change counters (effects), test them (var_* conditions) and fire on a signal; Lua reads and
 * writes the counters and raises signals. A signal an AI frame takes is cleared; during the tail
 * cut's wait it is held, like the events. Any thread. */
typedef struct {
    int16_t  vars[MHFU_EM_VARS];
    uint8_t  signals[MHFU_EM_SIGNALS];       /* 1: raised, not yet taken */
    uint8_t  broken;                         /* bit k: part k broke on this monster */
    uint8_t  _pad[3];
    uint32_t rng;                            /* xorshift32 state for chance */
    uint32_t entity;                         /* the monster it belongs to */
    uint8_t  rage;                           /* a request mhfu_em_rage queued, MHFU_EM_RAGE_* */
    uint8_t  _pad2[3];
} mhfu_em_board_t;

/* mhfu_em_board_t.rage */
#define MHFU_EM_RAGE_NONE 0
#define MHFU_EM_RAGE_ON   1
#define MHFU_EM_RAGE_OFF  2

/* Rage, through the engine's own levers (ENTITY.FLAGS, RAGE_TIMER), written by the brain in its
 * next AI frame: enrage sets the start pending unless the monster is enraged, calm sets one frame
 * of rage left while it is. mhfu_em_rage queues one on the board for that frame, since Lua must
 * not write the flags from its thread: 1 queued, 0 while nothing is wrapped. */
int  mhfu_em_rage(int enabled);

/* Off keeps the species' anger from ever starting rage (ENTITY.ANGER_THRESHOLD raised once per
 * monster, when it takes the board and when this is called); on restores the species' value.
 * On is the default, and the quest's end sets it. */
void mhfu_em_natural_rage(int enabled);

/* The tail cut only below pct percent of the monster's HP (1..100), 0 for any, -1 for none (a
 * model without a tail tip has nothing to drop). The cut's gate
 * (OBJ_VTABLE.CUT_GATE) of the wrapped species' vtable is wrapped, and it refuses at or above
 * pct for a monster of that vtable while the species' own gate runs on every other cut: it has
 * its own refusals. 0 while nothing is wrapped or pct is out of range. */
int  mhfu_em_sever_gate(int pct);

/* The counter's value; 0 for a bad index. */
int  mhfu_em_var(int index);
/* Counter index = value, cut to a s16; nothing for a bad index. */
void mhfu_em_set_var(int index, int value);
/* Raises the signal at index; 1, or 0 for a bad index. */
int  mhfu_em_signal(int index);
/* The board, or 0 before the framework's init. */
const volatile mhfu_em_board_t *mhfu_em_board(void);

/* The reaction replacement, one entry, the move player's: an enter-action of
 * entity with main_state and a sub in sub_mask (bit k = sub k), in an AI frame where the entity's
 * byte at offset gate shares a bit with parts, enters (to_main, to_sub) instead, unless a
 * substitution took it. Everything the engine did before the enter-action stands. entity 0 turns
 * it off. */
void mhfu_em_react(uint32_t entity, uint8_t main_state, uint32_t sub_mask, uint16_t gate,
                   uint8_t parts, uint8_t to_main, uint8_t to_sub);

/* Enter-actions the entry replaced since boot; last gets the latest's original
 * (mode << 16) | (main << 8) | sub. */
uint32_t mhfu_em_react_hits(uint32_t *last);

#ifdef __cplusplus
}
#endif
#endif /* MHFU_EM_VHOOK_H */
