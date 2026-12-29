/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Projectile kinds of a port's own: rows of the game's tables by kind whose motion, landing,
 * drawing and impact cases lead here (projectile_cases.S), told by a mhfu_own_projectile_t each. */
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
    uint8_t     _15[MHFU_PROJECTILE_NODE_SET_INDEX - 0x15];
    uint8_t     set_index;
    uint8_t     _27[MHFU_PROJECTILE_NODE_VOLUMES - 0x27];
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
    uint8_t     _AC[MHFU_PROJECTILE_NODE_CLOCK - 0xAC];
    int16_t     clock;
    uint8_t     _C4[MHFU_PROJECTILE_NODE_SCALE - 0xC4];
    mhfu_vec3_t scale;
} mhfu_projectile_node_t;

/* struct PROJECTILE_SPLASH */
typedef struct {
    uint16_t mesh, frames;
    float    start, end;
} mhfu_projectile_splash_t;

/* struct OWN_PROJECTILE */
typedef struct {
    uint8_t  kind, look, impact, _pad;
    uint16_t life, swing_frames;
    float    swings[MHFU_OWN_PROJECTILE_SWINGS_COUNT];
    float    height, hover;
    mhfu_projectile_splash_t splashes[MHFU_OWN_PROJECTILE_SPLASHES_COUNT];
} mhfu_own_projectile_t;

/* Leads the cases of the game's `kind` here; `own` is MHFU_OWN_PROJECTILES records, the same for
 * every kind, that stay. Each quest loads the tables anew. */
void mhfu_projectile_own(const mhfu_own_projectile_t *own, uint32_t kind);

/* The cases: each does its part and returns the address in the game to go on at. */
uint32_t mhfu_projectile_motion(mhfu_projectile_node_t *node);
uint32_t mhfu_projectile_land(mhfu_projectile_node_t *node);
/* `step`: what the drawing is at, 1 the shadow; `color`: ABGR. The mesh in the high word. */
uint64_t mhfu_projectile_draw(const mhfu_projectile_node_t *node, uint32_t *step, uint32_t *color);
uint32_t mhfu_projectile_impact(mhfu_projectile_node_t *node, uint32_t place);

#ifdef __cplusplus
}
#endif

#endif /* MHFU_PROJECTILE_H */
