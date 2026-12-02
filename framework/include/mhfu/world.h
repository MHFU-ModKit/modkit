/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Game state outside a single entity: screen, area, quest clock, player and map. */
#ifndef MHFU_WORLD_H
#define MHFU_WORLD_H

#include <stdint.h>
#include "types.h"
#include "addresses.gen.h"   /* MHFU_SCREEN_* */

#ifdef __cplusplus
extern "C" {
#endif

/* MHFU_SCREEN_STATE values (addresses.toml SCREEN_*). Code patches take only in MENU and TITLE,
 * while the JIT is cold. */
#define MHFU_WORLD_SCREEN_MENU    MHFU_SCREEN_MENU
#define MHFU_WORLD_SCREEN_TITLE   MHFU_SCREEN_TITLE
#define MHFU_WORLD_SCREEN_IN_AREA MHFU_SCREEN_IN_AREA
#define MHFU_WORLD_SCREEN_VILLAGE MHFU_SCREEN_VILLAGE

uint8_t     mhfu_world_screen_state(void);
uint16_t    mhfu_world_area_index(void);      /* the visible section; ENTITY.SECTION's encoding */
uint32_t    mhfu_world_quest_timer(void);     /* frames left at 30 Hz */
uint32_t    mhfu_world_player_hp(void);
mhfu_vec3_t mhfu_world_player_pos(void);      /* read from MHFU_CAM_VIEW_EYE */

/* 1 while in an area or on screen 22. Gate every ms0 access on it: the savedata utility
 * shares the non-reentrant Memory Stick driver, and a concurrent write freezes the load. */
int         mhfu_world_ms0_io_safe(void);

/* 1 while the hunter roams Pokke: PLAYER_ENTITY has the village's vtable and SCENE_OBJECT is in
 * FREE_ROAM_SCENES. Passive: reading the savedata utility's status would advance it under the
 * game. */
int         mhfu_world_village_roam(void);

/* Shows every big monster on the map (MHFU_MAP_PAINT); call at 2 Hz or faster. */
void        mhfu_world_paint_map(void);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_WORLD_H */
