/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The active quest's monster list. Edit it from a MHFU_EVENT_QUEST_TARGETS_BUILDING callback
 * (the quest handle is in its mhfu_quest_ctx_t), before the loading screen loads the models. */
#ifndef MHFU_QUEST_H
#define MHFU_QUEST_H

#include <stdint.h>
#include "ids.h"
#include "types.h"
#include "hooks.h"   /* mhfu_hook_rc_t */

#ifdef __cplusplus
extern "C" {
#endif

/* How many big monsters the quest lists, over all its waves. */
int mhfu_quest_monster_count(mhfu_quest_t quest);
int mhfu_quest_has(mhfu_quest_t quest, mhfu_monster_type_t id);

/* emId of the first big-monster record, or -1. */
int mhfu_quest_first_monster(mhfu_quest_t quest);

/* Every `from_species` of the quest becomes `to_species`, in the list and in the objectives that
 * hunt it; a record keeps its HP class, start area and direction. BADARG if there is none.
 * Also BADARG when the quest hunts both species.
 * A wave loads one species AI overlay: replace and add are BADARG, and change nothing, when a
 * wave would need two; and for the own number (own_species.h) while it is not ready. */
mhfu_hook_rc_t mhfu_quest_replace_monster(mhfu_quest_t quest, mhfu_monster_type_t from_species,
                                          mhfu_monster_type_t to_species);

/* Add `id` to the first wave as its second monster, with a target group of its own, which is
 * what makes it deal damage. It is a copy of the first one's record and need not be killed.
 * x/z are the spawn point, 0 keeps the copy's. NOSPACE once the wave holds two, BADARG in a
 * quest without a big monster. */
mhfu_hook_rc_t mhfu_quest_add_monster(mhfu_quest_t quest, mhfu_monster_type_t id,
                                      float x, float z);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_QUEST_H */
