/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Private contract between monster-ai's translation units; the core never includes it. */
#ifndef MHFU_MONSTER_AI_INTERNAL_H
#define MHFU_MONSTER_AI_INTERNAL_H

#include <stdint.h>
#include "mhfu/move.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The emulated clock, microseconds (monster_events.cpp). */
uint32_t mhfu_usec(void);

/* --- em_vhook (em_vhook.cpp) --- */
int  mhfu_em_init(void);
/* 1 while entity's tail cut waits for its drop: nothing of ours enters a pair meanwhile. */
int  mhfu_em_cut_waits(uint32_t entity);

/* --- move player (move.cpp) --- */
/* Its block and its quest handler; em_vhook's init calls it. */
int  mhfu_move_init(void);
/* The brain's rules on the flinch (em_vhook.cpp) own the reaction replacement through these: a
 * flinch of entity in parts (ENTITY.FLINCH_MASK bits) enters the carrier; entity 0 turns it off.
 * The move is not armed: the brain hands it over at the hit, while a replaced reaction waits for
 * the step. */
void mhfu_move_react_arm(uint32_t entity, uint8_t parts, uint8_t carrier_main,
                         uint8_t carrier_sub);
int  mhfu_move_react_pending(uint32_t entity);
void mhfu_move_react_take(const mhfu_move_t *move, const volatile mhfu_steer_spec_t *steer);

/* --- monster events (monster_events.cpp) --- */
/* Its block and its quest handler; the move player's init calls it. */
int  mhfu_monster_events_init(void);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_MONSTER_AI_INTERNAL_H */
