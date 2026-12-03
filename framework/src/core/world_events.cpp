/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* World events: the quest anchors' helpers raise QUEST_BEGINNING, QUEST_ENTERED and
 * MAP_SECTION_ENTERED; the registry poll raises MONSTER_SPAWNED and drives ai.cpp's spawn,
 * damage and death edges. */
#include <pspthreadman.h>

#include "mhfu/events.h"
#include "mhfu/world.h"
#include "mhfu/entity.h"
#include "internal.h"
#include "registry_watch.h"
#include "addresses.gen.h"

static uint32_t     g_last_quest_timer;
static uint16_t     g_last_area_index;
static volatile int g_quest_armed;   /* QUEST_BEGINNING fired, QUEST_ENTERED not yet */
static registry_watch_t g_watch;     /* what the registry poll reported (below) */

static void fill_ctx(mhfu_event_ctx_t *ctx, mhfu_event_id_t id, uint32_t cell,
                     const mhfu_regs_t *regs)
{
    ctx->event_id = id;  ctx->cell_value = cell;
    ctx->a0 = regs->a0; ctx->a1 = regs->a1; ctx->a2 = regs->a2; ctx->a3 = regs->a3;
    ctx->v0 = regs->v0; ctx->v1 = regs->v1; ctx->ra = regs->ra; ctx->sp = regs->sp; ctx->pc = regs->pc;
}

extern "C" void mhfu_event_dispatch_quest_beginning(mhfu_regs_t *regs)
{
    uint32_t cur  = mhfu_world_quest_timer();
    uint32_t prev = g_last_quest_timer;
    g_last_quest_timer = cur;
    if (prev != 0 || cur == 0) return;   /* the 0 -> non-zero edge: the quest commit */

    g_quest_armed = 1;
    /* The last quest's monsters are gone from the registry by now (it empties when a quest ends)
     * and the new ones not yet in it, so nothing stale can be reported again. */
    watch_forget(&g_watch);
    mhfu_event_ctx_t ctx;
    fill_ctx(&ctx, MHFU_EVENT_QUEST_BEGINNING, cur, regs);
    mhfu_event_fire(MHFU_EVENT_QUEST_BEGINNING, &ctx);
}

extern "C" void mhfu_event_dispatch_quest_entered(mhfu_regs_t *regs)
{
    uint16_t cur  = mhfu_world_area_index();
    uint16_t prev = g_last_area_index;
    if (cur == prev) return;
    g_last_area_index = cur;

    mhfu_map_section_ctx_t section_ctx;
    section_ctx.event_id         = MHFU_EVENT_MAP_SECTION_ENTERED;
    section_ctx.section_id       = cur;
    section_ctx.prev_section_id  = prev;
    section_ctx.quest_timer      = mhfu_world_quest_timer();
    section_ctx.screen_state     = mhfu_world_screen_state();
    section_ctx.is_in_quest_area = section_ctx.screen_state == MHFU_WORLD_SCREEN_IN_AREA;
    section_ctx._pad             = 0;
    mhfu_event_fire(MHFU_EVENT_MAP_SECTION_ENTERED, &section_ctx);

    if (!g_quest_armed) return;
    g_quest_armed = 0;
    mhfu_event_ctx_t ctx;
    fill_ctx(&ctx, MHFU_EVENT_QUEST_ENTERED, cur, regs);
    mhfu_event_fire(MHFU_EVENT_QUEST_ENTERED, &ctx);
}

/* --- registry poll ----------------------------------------------------------------------- */

/* Main and extra RAM: the engine ticks entity clones in the extra-RAM window too. */
static int entity_in_ram(uint32_t entity) { return entity >= MHFU_MAIN_RAM && entity < MHFU_EXTRA_RAM_END; }

static void dispatch_monster_spawned(int slot, uint32_t ent)
{
    uint8_t  type = mhfu_entity_monster_type(ent);
    uint16_t health   = mhfu_entity_hp(ent);
    mhfu_ai_on_monster_spawn(slot, ent, type, health);   /* every spawn: the HP tracker */

    if (mhfu_event_count(MHFU_EVENT_MONSTER_SPAWNED) == 0) return;
    mhfu_monster_spawn_ctx_t spawn_ctx;
    spawn_ctx.event_id     = MHFU_EVENT_MONSTER_SPAWNED;
    spawn_ctx.slot         = slot;
    spawn_ctx.entity_ptr   = ent;
    spawn_ctx.monster_type = type;
    spawn_ctx.entity_id    = *(volatile uint8_t *)(ent + MHFU_ENTITY_ID);
    spawn_ctx.hp           = health;
    spawn_ctx.size_scale   = mhfu_entity_size(ent);
    mhfu_event_fire(MHFU_EVENT_MONSTER_SPAWNED, &spawn_ctx);
}

extern "C" int mhfu_event_spawn_poll_thread(SceSize args, void *argp)
{
    (void)args; (void)argp;
    for (;;) {
        sceKernelDelayThread(200 * 1000);   /* 5 Hz */
        mhfu_status_beat(MHFU_FW_THREAD_SPAWN_POLL);
        watch_begin(&g_watch);
        /* reading game memory while the savedata utility starts froze the save load */
        if (!mhfu_world_ms0_io_safe()) continue;
        for (int slot = 1; slot < MHFU_ENTITY_REGISTRY_COUNT; slot++) {
            uint32_t cur = mhfu_entity_at(slot);
            if (!entity_in_ram(cur)) cur = 0;
            if (watch_spawned(&g_watch, slot, cur)) dispatch_monster_spawned(slot, cur);
        }
        mhfu_ai_poll_death();
    }
    return 0;
}
