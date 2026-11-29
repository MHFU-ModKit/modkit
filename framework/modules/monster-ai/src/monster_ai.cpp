/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* monster-ai's init: its monster events ride the AI poll, then em_vhook brings up the brain, the
 * move player and the monster events. */
#include "mhfu/ai.h"
#include "mhfu/module.h"
#include "mhfu/monster_events.h"
#include "monster_ai_internal.h"

static int monster_ai_init(void)
{
    mhfu_ai_add_poll(mhfu_monster_events_drain);
    return mhfu_em_init();
}

MHFU_MODULE_INIT(monster_ai_init);
