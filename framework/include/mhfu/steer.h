/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* A big monster's own move, steered one AI frame at a time: its turn, whether a wall ends it, and
 * travel the clip does not carry. The engine carries the clip's root motion itself and pushes the
 * monster out of walls (WALL_COLLIDE, after the AI step); this reads that frame's wall result,
 * turns YAW and moves POSITION, which that push-out then corrects as it does root motion.
 * Leaf functions: no engine call. */
#ifndef MHFU_STEER_H
#define MHFU_STEER_H

#include <stdint.h>

#include "addresses.gen.h"
#include "mhfu/types.h"

#ifdef __cplusplus
extern "C" {
#endif

/* YAW units, as ENTITY.YAW: 0x10000 a full turn, atan2(dx, dz). */
#define MHFU_STEER_TURN 0x10000

enum {
    MHFU_STEER_STILL = 0,  /* no turn */
    MHFU_STEER_HUNTER = 1, /* toward the hunter, at most `rate` a frame (TURN_TOWARD's step) */
    MHFU_STEER_AWAY = 2,   /* away from the hunter, the same way */
    MHFU_STEER_FIXED = 3,  /* `total` spread evenly over `frames` frames, or across the window */
    MHFU_STEER_AIM = 4,    /* the angle to the target seen as the clip starts: the code turn
                            * scaled to turn exactly that, or, with a window, spread across it */
};

enum {
    MHFU_STEER_HOLD_TURNS = 0,  /* the window's frames, and the blend's where it holds START */
    MHFU_STEER_HOLD_STANDS = 1, /* no turn while the clip stands still blending in */
    MHFU_STEER_HOLD_ONLY = 2,   /* only then, whatever the window */
};

enum { /* which way a move's travel by code goes (mhfu_steer_spec_t.along) */
    MHFU_STEER_ALONG_START = 0,    /* in the entity's own frame as the clip starts */
    MHFU_STEER_ALONG_FACING = 1,   /* in its own frame as it turns */
    MHFU_STEER_ALONG_TARGET = 2,   /* z forward along the bearing to the target on that frame */
    MHFU_STEER_ALONG_TARGET_Z = 3, /* the same, only the world z of it and of the lunge */
    MHFU_STEER_ALONG_FACED = 4,    /* in its own frame before it turns: it moves first */
};

enum {
    MHFU_STEER_GO = 0,    /* no wall ahead: the move goes on */
    MHFU_STEER_WALL = 1,  /* a wall ahead in the direction of travel: end the move */
    MHFU_STEER_STUCK = 2, /* and of class 2 (ENTITY.STUCK_WALL): end it into (0, 6) mode 1 */
};

typedef struct {
    uint8_t  turn;   /* MHFU_STEER_STILL .. MHFU_STEER_AIM */
    uint8_t  walls;  /* nonzero: report walls ahead */
    uint16_t rate;   /* HUNTER, AWAY: most YAW units a frame; the Tigrex charge steers 64 */
    int32_t  total;  /* FIXED: YAW units over the move, under one turn either way. AIM with a
                      * window: the most it turns, the short way; past half a turn it always turns
                      * to the side of its sign */
    uint16_t frames; /* FIXED: frames to spread `total` over, 1..0x7FFF */
    uint16_t dir;    /* direction of travel against YAW, YAW units: 0 forward, 0x8000 back */
    uint16_t win_from, win_to; /* HUNTER, AWAY: turn only while the clip frame is in
                                * [win_from, win_to); both 0: the whole move. mhfu_steer_move
                                * takes the frame the cursor leaves in this AI frame. FIXED, in
                                * mhfu_steer_move: `total` is spread across the window by the
                                * clip cursor and `frames` is not read; win_to 0: over `frames`.
                                * AIM: win_to 0 scales the code turn */
    uint8_t  hold;   /* HUNTER, AWAY: MHFU_STEER_HOLD_*, read by mhfu_steer_move */
    uint8_t  _pad[3];
} mhfu_steer_t;

/* atan2(dx, dz) in YAW units, within one unit. */
uint16_t mhfu_steer_bearing(float delta_x, float delta_z);
/* `yaw` turned toward `want` by at most `rate`, the short way; `want` once within `rate`. */
uint16_t mhfu_steer_toward(uint16_t yaw, uint16_t want, uint16_t rate);
/* The angle from `yaw` to the bearing of `target` from `position`, the short way, + to the left;
 * 0 without a target or on it. */
int16_t mhfu_steer_angle(const float *position, const mhfu_vec3_t *target, uint16_t yaw);
/* Frame `frame`'s share of `total` over `frames`: the shares of frames 0..frames-1 sum to it. */
int32_t mhfu_steer_share(int32_t total, uint16_t frames, uint16_t frame);
/* ENTITY.WALL_SECTORS bits within 22.5 degrees of `dir` (0xC0000003 for 0, EM75_COLLIDED's). */
uint32_t mhfu_steer_ahead(uint16_t dir);
/* MHFU_STEER_GO, _WALL or _STUCK for one frame's ENTITY.WALL_SECTORS and STUCK_WALL. */
int mhfu_steer_wall(uint32_t sectors, uint8_t stuck, uint16_t dir);

/* One AI frame of a move on `entity` (its ENTITY fields), `frame` frames in: the wall result of
 * the frame before, and, while it is MHFU_STEER_GO, YAW turned as `steer` says toward `hunter`. The
 * window is read against `frame`, the clip frame there. */
int mhfu_steer_step(void *entity, const mhfu_vec3_t *hunter, const mhfu_steer_t *steer,
                    uint16_t frame);
#ifndef MHFU_HOST
/* mhfu_steer_step on a game entity, toward PLAYER_ENTITY. */
int mhfu_steer_frame(uint32_t entity, const mhfu_steer_t *steer, uint16_t frame);
#endif

/* --- a move's steering, as the move player runs it (move.cpp) ------------------------------- */

/* MHFU_STEER_KEY_STEP, _KEYS, _SAMPLES, _TURNS, _EXTRAS, _SPEEDS, _SLIDES and _TRAVEL_SCALE are
 * consts in addresses.toml */

/* struct TRAVEL_SAMPLE in addresses.toml: x, z in 1/MHFU_STEER_TRAVEL_SCALE world units */
typedef struct {
    int16_t x, z;
} mhfu_travel_sample_t;

/* as the clip starts or at `at`; as the step before took it (mhfu_steer_state_t.sight_x); anew in
 * each AI frame */
enum { MHFU_LUNGE_START, MHFU_LUNGE_KEPT, MHFU_LUNGE_NOW, MHFU_LUNGE_AHEAD };

/* struct STEER_LUNGE in addresses.toml; near, span, base and range are times ENTITY.SIZE_SCALE */
typedef struct {
    uint16_t lo, hi;  /* clip frames, the window (lo, hi]; hi 0: no lunge */
    float near, span, base, range;
    uint16_t sight; /* MHFU_LUNGE_*: the bearing it goes along */
    uint16_t at;   /* clip frame its distance and bearing are taken at; 0: as the clip starts */
} mhfu_steer_lunge_t;

/* struct STEER_SPEED in addresses.toml */
typedef struct {
    uint16_t frame, percent; /* from clip frame `frame` on the clip plays at `percent` of its speed */
} mhfu_steer_speed_t;

/* struct STEER_SLIDE in addresses.toml */
typedef struct {
    uint16_t from;            /* YAW units, the least size of the angle left; 0: none */
    mhfu_travel_sample_t step; /* an AI frame's way at clip speed 1, world x and z */
} mhfu_steer_slide_t;

/* What a move that settles does in each AI frame it stands blending in (STEER_STATE.SETTLE and
 * SLIDE in addresses.toml), for the angle the move before it left. */
typedef struct {
    int16_t turn;               /* YAW units */
    mhfu_travel_sample_t slide; /* mhfu_steer_slide_t.step */
} mhfu_steer_settle_t;

/* struct STEER_SPEC in addresses.toml */
typedef struct {
    mhfu_steer_t steer;
    uint16_t key_count;   /* 0: the clip does not turn YAW */
    uint8_t  stuck_main, stuck_sub, stuck_mode; /* entered on a class-2 wall: em75's (0,6) mode 1 */
    uint8_t  along;       /* MHFU_STEER_ALONG_*: the frame `samples` are in */
    uint8_t  extra_count, speed_count;
    uint8_t  settles;     /* > 0: `samples` and `turns` begin once its clip has blended in; the move
                           * turns out the angle the move before it left till then
                           * (mhfu_steer_state_t.settle), if that hands over at least this n: 16,
                           * more than a nibble of HAND holds, never */
    uint16_t keys[MHFU_STEER_KEYS]; /* YAW every KEY_STEP clip frames, the last at the clip's end:
                                     * the port's turns module (mhfu_port.travel.Turn) */
    uint16_t sample_count;          /* 0: no travel by code */
    mhfu_steer_lunge_t lunge;
    mhfu_travel_sample_t samples[MHFU_STEER_SAMPLES]; /* the monster's own (x, z) at k * KEY_STEP on
                                     * the step's clock (mhfu_steer_state_t), cumulative, in its
                                     * frame as the clip starts (x its left, z forward); held past
                                     * the last. The first moves it in the AI frame that starts it, the
                                     * one past the clip's end in the AI frame that ends it */
    uint16_t turn_count;            /* 0: no code turn */
    int16_t  turns[MHFU_STEER_TURNS]; /* the donor's entity-yaw curve: YAW units turned since the
                                     * move's start at k * KEY_STEP on the clock, cumulative
                                     * mod a turn, held past the last; the entity's own yaw (`base`) moves by
                                     * its change, the keys ride on top */
    mhfu_steer_t extras[MHFU_STEER_EXTRAS]; /* turns after `steer`'s in the same AI frame; their
                                     * walls and dir are not read */
    mhfu_steer_speed_t speeds[MHFU_STEER_SPEEDS]; /* by frame, rising; full speed before the first */
    mhfu_steer_slide_t slides[MHFU_STEER_SLIDES]; /* by `from`, rising; read with `settles` */
} mhfu_steer_spec_t;

/* struct STEER_STATE in addresses.toml */
typedef struct {
    mhfu_steer_spec_t next; /* taken in the AI frame that starts its clip */
    mhfu_steer_spec_t now;
    uint16_t base;          /* the entity's own YAW: the curve and the ramp add to it */
    uint8_t  wall;          /* the last frame's MHFU_STEER_* */
    float    cursor;        /* the cursor the step saw last */
    uint16_t yaw0, yaw;     /* BASE as the clip starts, and YAW as the step left it */
    uint16_t way;           /* the yaw `samples` go along unless they turn: YAW0, or the bearing to
                             * the target on that frame */
    float    sight_x, sight_z; /* the bearing to the target as the last clip started whose lunge
                                * does not keep it, a unit vector in world axes */
    float    lunge_x, lunge_z; /* the lunge's whole length, world axes, set as the clip starts */
    uint8_t  keep;          /* the step started in place: it keeps `base` */
    uint16_t blend;         /* part 0's CLIP_BLOCK.BLEND right after the dispatch */
    int16_t  ramp;          /* the YAW jump at the switch, falling to 0 as the pose blends in */
    float    turn_scale;    /* the code turn's factor, set as the clip starts: 1, or for AIM the
                             * angle to the target over the curve's total */
    float    stood;         /* KEY_STEP for each AI frame the cursor stood: the clock that travel and
                             * code turn go by is this and the clip frames since the start */
    float    rate;          /* ENTITY.CLIP_RATE as the engine has it this AI frame */
    uint8_t  paced;         /* the move changed it */
    mhfu_steer_settle_t settle;
} mhfu_steer_state_t;

/* Part 0's clip block as the move player reads it each AI frame. */
typedef struct {
    float   start;      /* the clip frame the move began at */
    float   cursor;
    float   loop_start;
    float   end;
    float   speed;      /* CLIP_BLOCK.SPEED: clip frames an AI frame, 2.0 calm */
    int32_t blend;      /* CLIP_BLOCK.BLEND now */
    mhfu_travel_sample_t lead; /* MOVE.LEAD, if `leads` */
    uint8_t leads, still;      /* `still`: the lead is taken whole in the blend's last frame */
} mhfu_steer_clip_t;

/* No turn, no walls; a class-2 wall ends into (0,6) mode 1, as the Tigrex charge does. */
void mhfu_steer_init_spec(mhfu_steer_spec_t *spec);
/* The curve's YAW at clip frame `cursor`, the keys joined by straight lines and held past the
 * last; 0 without keys. Exact on the keys, where the engine's cursor sits at speed 2. */
uint16_t mhfu_steer_curve(const volatile mhfu_steer_spec_t *spec, float cursor);
/* The percent of its speed the clip plays at from clip frame `cursor`; 100 without speeds. */
uint16_t mhfu_steer_speed(const volatile mhfu_steer_spec_t *spec, float cursor);
/* sin and cos of YAW `yaw`, within 1e-6. */
void mhfu_steer_sincos(uint16_t yaw, float *sine, float *cosine);
/* One AI frame of a move (move.cpp's seam), `frame` its playing frames from 1, 0 the one
 * that starts its clip and takes NEXT; a cursor that went back (a loop) carries the curve's turn
 * over; YAW = base + curve + ramp, the base turned by the spec's modes, `steer` then `extras` (HUNTER and AWAY toward `target`, at the
 * rate times clip->speed / 2, only while the cursor of the frame before is in the window and as
 * `hold` says; FIXED and AIM with a window across it by the cursor), and by the code turn (the
 * change of `turns` over the clock, from 0 before frame 0, times st->turn_scale: 1, or for AIM
 * without a window the angle to `target` on frame 0 over the curve's last value, so the move turns
 * exactly that angle). Frame 0 keeps `base` when the step started in place (st->keep), else sets it
 * to YAW, and the ramp starts at the jump that keeps YAW continuous, falling to 0 by the weight
 * the engine blends the pose with (Hermite, by clip->blend out of st->blend). By that weight
 * clip->lead moves POSITION too, a KEY_STEP of clip frames' worth at clip->speed, along `base`. Then POSITION moves by the change of the travel curve over the clock,
 * from 0 before frame 0, and of the lunge between the cursor of the frame before and this one:
 * the curve turned as spec->along says (FACED: before the turns), the lunge along the bearing to
 * `target` on frame 0 or as the cursor comes to its `at`, or
 * as lunge.sight says, both scaled by ENTITY.SIZE_SCALE. Returns the wall result of the frame
 * before, from frame 2, and then moves nothing. */
int mhfu_steer_move(void *entity, const mhfu_vec3_t *target, volatile mhfu_steer_state_t *state,
                    uint32_t frame, const mhfu_steer_clip_t *clip);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_STEER_H */
