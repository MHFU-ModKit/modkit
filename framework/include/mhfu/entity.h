/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Entity access: the registry (MHFU_ENTITY_REGISTRY, MHFU_ENTITY_REGISTRY_COUNT slots; slot 0 is
 * never the player, 0 = empty) and typed fields, whose offsets are the MHFU_ENTITY_* macros. */
#ifndef MHFU_ENTITY_H
#define MHFU_ENTITY_H

#include <stdint.h>
#include "ids.h"
#include "types.h"

#ifdef __cplusplus
extern "C" {
#endif

uint32_t mhfu_entity_at(int slot);             /* the pointer in slot, or 0 */
int      mhfu_entity_slot_of(uint32_t ent);    /* ent's slot, or -1 */
int      mhfu_entity_is_alive(uint32_t ent);   /* still in the registry */

/* Up to max live entities of one monster type into out; returns how many. */
int mhfu_entity_list(mhfu_monster_type_t type, uint32_t *out, int max);

/* 1 when the entity's species is a big monster by the engine's species row; in a quest only. */
int mhfu_entity_is_bigmonster(uint32_t ent);

/* Field access; 0 or a no-op for a pointer outside RAM. */
uint8_t     mhfu_entity_monster_type(uint32_t ent);
uint16_t    mhfu_entity_hp(uint32_t ent);
float       mhfu_entity_size(uint32_t ent);
void        mhfu_entity_set_size(uint32_t ent, float size);       /* every size mirror */
mhfu_vec3_t mhfu_entity_pos(uint32_t ent);
void        mhfu_entity_set_pos(uint32_t ent, mhfu_vec3_t position);  /* and the translation row */
uint16_t    mhfu_entity_yaw(uint32_t ent);
void        mhfu_entity_set_yaw(uint32_t ent, uint16_t yaw);
uint8_t     mhfu_entity_ai_state(uint32_t ent);                /* byte at ENTITY.ANIM_SPEED; 2 = engaged */
int         mhfu_entity_engaged(uint32_t ent);                 /* ENGAGE >= 0.5 */
uint16_t    mhfu_entity_section(uint32_t ent);
void        mhfu_entity_set_section(uint32_t ent, uint16_t section);

/* Render a swapped monster in section (pass the player's area index): sets the two things
 * MHFU_VISIBILITY_GATE checks, SECTION and FLAGS bit 0x8000. */
void mhfu_entity_make_visible(uint32_t ent, uint16_t section);

/* Same-species clone into scratch RAM: a deep copy with its self-pointers rebased, spliced
 * onto the update chain and into a free registry slot, calm. It shares the source's model
 * and overlay, so that species must be resident. Returns the clone, or 0. */
uint32_t mhfu_entity_clone(uint32_t src);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_ENTITY_H */
