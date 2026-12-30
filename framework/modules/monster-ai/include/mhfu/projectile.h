/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Projectile kinds of a port's own. To the game all are MHFU_OWN_PROJECTILE_KIND, whose cases lead
 * here (projectile_cases.S); a node's VARIANT says which mhfu_own_projectile_t it is. */
#ifndef MHFU_PROJECTILE_H
#define MHFU_PROJECTILE_H

#include <stdint.h>

#include "addresses.gen.h"
#include "mhfu/types.h"

#ifdef __cplusplus
extern "C" {
#endif

/* struct PROJECTILE_NODE in addresses.toml */
typedef struct {
    uint8_t     _head[MHFU_PROJECTILE_NODE_KIND];
    uint8_t     kind;
    uint8_t     _0E[MHFU_PROJECTILE_NODE_OWNER - 0x0E];
    uint32_t    owner;
    uint8_t     alive;
    uint8_t     _15[MHFU_PROJECTILE_NODE_RECORD - 0x15];
    uint32_t    record[MHFU_ATTACK_RECORD_SIZE / 4];
    uint32_t    volumes;
    uint8_t     _38[MHFU_PROJECTILE_NODE_POSITION - 0x38];
    mhfu_vec3_t position;
    uint8_t     _4C[MHFU_PROJECTILE_NODE_BEFORE - 0x4C];
    mhfu_vec3_t before;
    uint8_t     _5C[MHFU_PROJECTILE_NODE_STATE - 0x5C];
    uint32_t    state;
    uint8_t     _80[MHFU_PROJECTILE_NODE_VARIANT - 0x80];
    uint8_t     variant;
    uint8_t     _8C[MHFU_PROJECTILE_NODE_YAW - 0x8C];
    uint32_t    yaw;
    uint8_t     _98[MHFU_PROJECTILE_NODE_VELOCITY - 0x98];
    mhfu_vec3_t velocity;
    uint8_t     _AC[MHFU_PROJECTILE_NODE_GRAVITY - 0xAC];
    float       gravity;
    uint8_t     _B8[MHFU_PROJECTILE_NODE_CLOCK - 0xB8];
    int16_t     clock;
    uint8_t     _C4[MHFU_PROJECTILE_NODE_BONE - 0xC4];
    int16_t     bone;
    uint8_t     _11A[MHFU_PROJECTILE_NODE_SCALE - 0x11A];
    union {
        mhfu_vec3_t scale;
        struct { uint32_t clip, next; } pattern; /* the owner's clip, the strike to come */
    };
    uint8_t     _13C[MHFU_PROJECTILE_NODE_TRAIL - 0x13C];
    mhfu_vec3_t trail[MHFU_PROJECTILE_NODE_TRAIL_COUNT];
} mhfu_projectile_node_t;

/* struct PROJECTILE_SPLASH */
typedef struct {
    uint32_t tint_frames; /* TINT, and FRAMES in the high byte */
    uint16_t mesh, start, end, _unused;
} mhfu_projectile_splash_t;

/* struct PROJECTILE_TRAIL */
typedef struct {
    uint32_t tint_alpha; /* TINT, and ALPHA in the high byte */
    uint16_t mesh, start, end;
    uint8_t  every, life, blend, shared, rides, faces;
} mhfu_projectile_trail_t;

/* struct PROJECTILE_STRIKE */
typedef struct { uint16_t frame, angle, distance; } mhfu_projectile_strike_t;

/* struct OWN_PROJECTILE */
typedef struct {
    uint8_t     look, impact, fuse, turns;
    uint16_t    life, hits, mesh, swing_frames;
    float       speed, gravity;
    mhfu_vec3_t offset;
    float       swings[MHFU_OWN_PROJECTILE_SWINGS_COUNT];
    uint16_t    patterns[MHFU_OWN_PROJECTILE_PATTERNS_COUNT];
    float       height, hover;
    mhfu_projectile_splash_t splashes[MHFU_OWN_PROJECTILE_SPLASHES_COUNT];
    mhfu_projectile_trail_t trail;
    uint32_t    tint;
    uint32_t    record[MHFU_ATTACK_RECORD_SIZE / 4];
    uint8_t     volumes[MHFU_OWN_PROJECTILE_SIZE - MHFU_OWN_PROJECTILE_VOLUME];
} mhfu_own_projectile_t;

/* Leads the cases of the game's `kind` here; `own` is MHFU_OWN_PROJECTILES records that stay. Each
 * quest loads the tables anew. */
void mhfu_projectile_own(const mhfu_own_projectile_t *own, uint32_t kind);

/* The cases: each does its part and returns the address in the game to go on at. */
uint32_t mhfu_projectile_motion(mhfu_projectile_node_t *node);
uint32_t mhfu_projectile_land(mhfu_projectile_node_t *node);
/* The game's case of the kind it is drawn as: its parts as it starts, and how they turn. */
uint32_t mhfu_projectile_init(const mhfu_projectile_node_t *node);
uint32_t mhfu_projectile_spin(const mhfu_projectile_node_t *node);
/* `step`: what the drawing is at, 1 the shadow, and from its fifth word on where; `color`: ABGR.
 * The owner's effect model and its textures, then the one all share. The mesh in the high word. */
uint64_t mhfu_projectile_draw(const mhfu_projectile_node_t *node, uint32_t *step, uint32_t *color,
                              uint32_t model, uint32_t textures, uint32_t shared_model,
                              uint32_t shared_textures);
uint32_t mhfu_projectile_impact(mhfu_projectile_node_t *node, uint32_t place);

#ifdef __cplusplus
}
#endif

#endif /* MHFU_PROJECTILE_H */
