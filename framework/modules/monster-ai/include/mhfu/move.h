/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The move player: a big monster plays one of its executor entries as a move of its own.
 *
 * A move rides a native CARRIER pair, entered through the engine's enter-action so the host
 * provisions it and its handler runs; on the next AI step the move's entry goes to the executor,
 * which puts the clip on every body part. Each attack spawns when the timing part's cursor
 * crosses its frame, and an attack with an end frame is ended there (or when the move ends
 * first) through the node's own end state; without one it lives as long as its record says. The
 * move ends when its clip does (the carrier hands off to the brain, or
 * the move enters its back pair), when the timing part's cursor reaches STOP, after LENGTH frames,
 * or when anything else changes the pair, a reaction first of all.
 *
 * START and STOP are clip frames, so they hold whatever the blend and the cursor's rate are: the
 * clip starts at START (the executor's a3) and an attack before it never spawns, one at it spawns
 * on the first playing frame. LENGTH counts AI frames from the dispatch instead, the blend's
 * (2 to 5, the cursor held at START) among them, at the cursor's SPEED (2.0 a frame calm, 2.8
 * enraged).
 *
 * With SKIP the host AI step does not run while the clip plays, except
 * on a frame with a hit pending, so the brain cannot cut in; the host still takes the damage.
 * While a move plays, the host's animation events for the entry its clip sits in (attacks and
 * effects at the host clip's frames) are skipped, unless HOST_ATTACKS keeps them.
 *
 * A hub, which carries most moves, raises ENTITY.SCRIPT_WAKE when entered, as the notice does, and
 * the AI script, run on the next host step, enters its next pair and so ends the carrier. The start
 * clears the wake, and a move with HOLD_SCRIPT clears it where it enters its back pair, so the
 * script resumes only when the carrier hands back.
 *
 * A move that ends with a successor on its carrier (em_vhook's AFTER, mhfu_em_chain) hands over in
 * place: the end's attacks are ended and the successor's entry goes to the executor in the same AI
 * frame, before the host step, so the carrier's handler (the hub's clip) never runs between the two.
 * The steering carries over (steer.h): the successor keeps the entity's own YAW, and the turn the
 * clips' facings make is blended out over the successor's blend.
 *
 * The steering may set the clip's speed from a clip frame on (STEER_SPEC.SPEEDS): the player scales
 * ENTITY.CLIP_RATE for it from the dispatch on and gives the engine's back when the move ends.
 *
 * A move asked for while the monster's notice runs (the player's ENTITY.AWARE bit set,
 * COMBAT_MODE still 0: the roar, the hub, the AI script's combat entry) waits for it, up to
 * MHFU_MOVE_WAIT AI frames, unless the call FORCEs it. One asked for while the tail cut waits for
 * its drop (mhfu/em_vhook.h) starts after the drop, forced or not.
 *
 * A reaction can be replaced by a move (mhfu_move_react): the engine's own reaction runs up to
 * its enter-action (FLINCH_PARTS counters, pending damage into HP), which then enters the move's
 * carrier instead; the move plays from the next AI step.
 *
 * It runs on em_vhook's slot-29 step (mhfu_em_step), so the species must be wrapped
 * (mhfu_em_installed); the step is in from the species' spawn. A brain rule on the flinch
 * (mhfu_em_rule) takes the reaction replacement over. The calls only write the move block: safe
 * from any thread. */
#ifndef MHFU_MOVE_H
#define MHFU_MOVE_H

#include <stdint.h>

#include "addresses.gen.h"
#include "mhfu/steer.h"
#include "mhfu/monster_events.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MHFU_MOVE_MAX_ATTACKS 4
#define MHFU_MOVE_MAX_NEAR 3
#define MHFU_MOVE_NO_PAIR 0xFFu   /* back_main: no back pair, the carrier hands off itself */

/* struct MOVE_ATTACK and MOVE in addresses.toml */
typedef struct {
    uint16_t frame;   /* clip frame */
    uint16_t id;      /* the species' attack record; a projectile's kind | variant << 8; an
                       * flame's kind | MHFU_MOVE_FLAME << 8 */
    uint16_t end;     /* clip frame the node is ended at; 0 = its own life; a projectile's pitch */
    uint8_t  bone;    /* the bone a projectile or a flame leaves; 0 = an attack */
    int8_t   yaw;     /* a projectile's, 0x100 a turn, to mhfu_move_yaw */
} mhfu_move_attack_t;

typedef struct {
    uint16_t entry;                       /* executor entry: the clip */
    uint16_t length;                      /* AI frames from the dispatch; 0 = until the clip ends */
    uint8_t  carrier_main, carrier_sub;
    uint8_t  back_main, back_sub, back_mode;
    uint8_t  skip;
    uint8_t  part;                        /* body part whose cursor times the attacks */
    uint8_t  attack_count;
    mhfu_move_attack_t attacks[MHFU_MOVE_MAX_ATTACKS];
    uint32_t spawner;                     /* 0 = MHFU_TIGREX_ATTACK_SPAWN */
    uint8_t  host_attacks;                /* 1 keeps the host entry's animation events */
    uint8_t  force;                       /* this call: 1 starts while the monster's notice runs */
    uint8_t  hold_script;                 /* 1: entering the back pair clears ENTITY.SCRIPT_WAKE, so the
                                           * AI script does not pick between this move and the one that
                                           * follows (em_vhook sets it for a move with an AFTER) */
    int8_t   blend;                       /* the executor's a2: twice the AI frames the clip stands
                                           * at START blending in, negative where the monster has no
                                           * root motion then, 1 a cut; 0 = the row's own, or the
                                           * dispatch's before it (MHFU_BLEND_FRAMES) */
    uint16_t start;                       /* clip frame the clip starts at (the executor's a3); 0 = the
                                           * row's own, frame 0 on em75 */
    uint16_t stop;                        /* the move ends when part's cursor reaches this clip
                                           * frame; past the clip's end it holds the last pose till
                                           * then (at most MOVE_HOLDS frames); 0 = none */
    mhfu_travel_sample_t lead;            /* what the clip moves the monster by in the KEY_STEP clip
                                           * frames before START: with LEADS the monster moves by it
                                           * while the clip blends in, by the pose's weight, in place
                                           * of the engine's root motion (steer.h); a negative BLEND
                                           * takes it whole in the last frame */
    uint8_t  leads;
    uint8_t  near_how;                    /* MHFU_MOVE_NEAR_* */
    uint16_t near_frames[MHFU_MOVE_MAX_NEAR];  /* the move ends already as part's cursor comes to
                                           * one of these clip frames, in a loop each time round,
                                           * if the target is nearer than `near`; 0 = none */
    uint16_t near;                        /* a distance, times the monster's size */
} mhfu_move_t;

/* near_how: */
#define MHFU_MOVE_NEAR_OVER 1  /* that ends the move's pair: no AFTER */
#define MHFU_MOVE_NEAR_ONCE 2  /* it is enough that the target was near once */
#define MHFU_MOVE_NEAR_PAST 4  /* or that the monster has gone further than the target was */
#define MHFU_MOVE_NEAR_PASS 4  /* the shift of how many of the frames it lets pass from then on */
#define MHFU_MOVE_NEAR_COVERS 8  /* at any frame instead, from near_frames[0] on, once the monster has
                                  * gone `near`, signed, further along its YAW than the target was at
                                  * that frame, or as the clip started */
#define MHFU_MOVE_NEAR_WALKS (MHFU_MOVE_NEAR_COVERS | 1 << MHFU_MOVE_NEAR_PASS)
/* the same, going on with what the move before it had left of its way, `near` more */

/* MOVE_STATE.STATE */
enum { MHFU_MOVE_IDLE, MHFU_MOVE_ENTERING, MHFU_MOVE_PLAYING, MHFU_MOVE_AFTER, MHFU_MOVE_DONE };
/* MOVE_STATE.END: MHFU_MOVE_END_* from addresses.toml's [enum.MOVE_END] */

/* MOVE.BLEND for a blend of `frames` AI frames, at most MHFU_BLEND_MOST; negative: without root
 * motion */
#define MHFU_BLEND_FRAMES(frames) ((int8_t)((frames) ? 2 * (frames) : 1))
#define MHFU_BLEND_MOST 63

#define MHFU_MOVE_WAIT 450      /* AI frames a move waits for the monster's notice to run */

/* mhfu_move_react kinds */
enum {
    MHFU_REACT_FLINCH,        /* em75's flinch pairs (4, 0|1|5|6|8) in an AI frame with FLINCH_MASK */
};

/* struct MOVE_STATE in addresses.toml */
typedef struct {
    uint32_t magic, started, pending;
    uint8_t  state, end, skipping, over;
    uint32_t entity, frames, skipped;
    uint16_t end_pair;
    uint8_t  seen, let_pass;
    uint32_t end_frame;
    uint32_t node[3];
    float    clip_end[3], peak[3];
    uint32_t spawn_frame[MHFU_MOVE_MAX_ATTACKS];
    float    spawn_cursor[MHFU_MOVE_MAX_ATTACKS];
    uint32_t spawn_node[MHFU_MOVE_MAX_ATTACKS];
    mhfu_move_t move, next;
    uint32_t next_entity;
    uint32_t node_vtable[MHFU_MOVE_MAX_ATTACKS];
    uint32_t ended_frame[MHFU_MOVE_MAX_ATTACKS];
    uint8_t  ended_state[MHFU_MOVE_MAX_ATTACKS];
    mhfu_steer_state_t steer;
    mhfu_move_t react;                    /* the move that replaces REACT_KIND on REACT_ENTITY */
    mhfu_steer_spec_t react_steer;
    uint32_t react_entity;                /* 0: no reaction is replaced */
    uint8_t  react_kind, react_parts, react_part, _pad2;  /* FLINCH_MASK and MOST_DAMAGED_PART */
    uint32_t reactions;                   /* reactions replaced */
    uint32_t react_seen;                  /* mhfu_em_react_hits taken */
    uint32_t react_pair;                  /* the replaced enter-action: (mode<<16)|(main<<8)|sub */
    uint32_t waited;                      /* AI frames NEXT waited for the notice */
    uint32_t events;                      /* the monster-event block (MONSTER_EVENTS) */
    uint32_t end_counts[MHFU_MOVE_END_COUNT];  /* moves ended, END_COUNTS[reason - 1] */
    float    from[3];                     /* where the clip started, x and z, and the target's
                                           * distance then; with NEAR_COVERS where it was an AI
                                           * frame ago and how far it still goes */
} mhfu_move_state_t;

/* em75's alert hub, the carrier a move rides unless it names one (moves.HUBS in mhfu-port) */
#define MHFU_MOVE_HUB_MAIN 0
#define MHFU_MOVE_HUB_SUB  2

/* entry on the carrier (0,2), em75's alert hub (one dispatch, then the brain once the clip
 * ends; (0,1) becomes (0,2) under ENTITY+0x4B9): no back pair, no attacks, timed on part 0 */
void mhfu_move_init_spec(mhfu_move_t *move, uint16_t entry);

/* Starts mv on entity at its next AI step, ending a move it plays; 0 while nothing is wrapped. */
int  mhfu_move_play(uint32_t entity, const mhfu_move_t *move);

/* Ends the move at the next AI step; the carrier keeps running and hands off itself. */
void mhfu_move_stop(void);

/* The steering the next move takes as its clip starts (STEER_STATE.NEXT): give one
 * before each mhfu_move_play, mhfu_steer_init_spec's for none. */
void mhfu_move_steer(const mhfu_steer_spec_t *steer);

/* The block, or 0 before the framework's init. */
const volatile mhfu_move_state_t *mhfu_move_state(void);

/* Where the monster aims: the address of ENTITY.POSITION of the object ENTITY.TARGET points at
 * (the player or a comrade), the player's when that is 0 or not in RAM. The one place the target
 * is resolved: the move's turn and lunge, and the brain's distance and side gates, read it. */
uint32_t mhfu_move_target_pos(uint32_t entity);
/* The monster's own yaw: STEER_STATE.BASE while a move plays on it, whose clip's turn YAW has on
 * top, else YAW. */
uint16_t mhfu_move_yaw(uint32_t entity);
/* The angle to the target from that, in YAW units, + to its left. */
int16_t mhfu_move_angle(uint32_t entity);

/* Replaces reaction `kind` of entity with mv (and steer, NULL for none) from the next one on, until
 * called again or a brain rule on the flinch is installed; mv NULL stops it. 0 while nothing is
 * wrapped. */
int  mhfu_move_react(int kind, uint32_t entity, const mhfu_move_t *move,
                     const mhfu_steer_spec_t *steer);

#ifdef __cplusplus
}
#endif
#endif /* MHFU_MOVE_H */
