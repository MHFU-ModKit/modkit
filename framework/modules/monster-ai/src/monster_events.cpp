/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Monster events (mhfu/monster_events.h). The step side runs on the game thread inside the
 * engine's AI step: it compares cells, appends to a ring and never logs. The poll side empties the
 * ring into the event registry. One writer and one reader: the step moves HEAD after writing a
 * record, the poll moves TAIL after reading one. The block lives in partition memory, like the
 * move player's, because thread stacks reach into the PRX image. */
#include "mhfu/monster_events.h"
#include "mhfu/own_species.h"
#include "mhfu/memory.h"
#include "mhfu/log.h"
#include "addresses.gen.h"
#include "internal.h"
#include "monster_ai_internal.h"
#include <stddef.h>

#ifndef MHFU_HOST
#include <pspsysmem.h>
#include <pspthreadman.h>
extern "C" uint32_t mhfu_usec(void) { return sceKernelGetSystemTimeLow(); }
#else
extern "C" uint32_t mhfu_host_usec(void);
extern "C" uint32_t mhfu_usec(void) { return mhfu_host_usec(); }
#endif

#define OWNER "mhfu_events"
#define MAGIC 0x45564E54u   /* 'EVNT' */
#define DEAD  5             /* MAIN_STATE of a dead monster */
#define CAUSE_FLAG 0x8u     /* ENTITY.FLAGS bit EYE_UPDATE wants */
#define TAIL_BIT 0x1u       /* ENTITY.SEVERED */

static_assert(sizeof(mhfu_monster_event_t) == MHFU_MONSTER_EVENT_SIZE, "MONSTER_EVENT layout");
static_assert(offsetof(mhfu_monster_event_t, kind) == MHFU_MONSTER_EVENT_KIND, "MONSTER_EVENT layout");
static_assert(offsetof(mhfu_monster_event_t, data) == MHFU_MONSTER_EVENT_DATA, "MONSTER_EVENT layout");
static_assert(sizeof(mhfu_monster_watch_t) == MHFU_MONSTER_WATCH_SIZE, "MONSTER_WATCH layout");
static_assert(offsetof(mhfu_monster_watch_t, enraged) == MHFU_MONSTER_WATCH_ENRAGED, "MONSTER_WATCH layout");
static_assert(offsetof(mhfu_monster_watch_t, edges) == MHFU_MONSTER_WATCH_EDGES, "MONSTER_WATCH layout");
static_assert(offsetof(mhfu_monster_events_t, watch) == MHFU_MONSTER_EVENTS_WATCH, "MONSTER_EVENTS layout");
static_assert(offsetof(mhfu_monster_events_t, ring) == MHFU_MONSTER_EVENTS_RING, "MONSTER_EVENTS layout");
static_assert(sizeof(mhfu_monster_events_t) == MHFU_MONSTER_EVENTS_SIZE, "MONSTER_EVENTS layout");
static_assert(MHFU_MONSTER_EVENTS_RING_COUNT == MHFU_MONSTER_EVENT_RING, "MONSTER_EVENTS layout");
static_assert(MHFU_MONSTER_EVENTS_WATCH_COUNT == MHFU_MONSTER_EVENT_WATCH, "MONSTER_EVENTS layout");
static_assert(MHFU_EVENT_BIGMONSTER_CALMED - MHFU_EVENT_BIGMONSTER_NOTICED
              == MHFU_MONSTER_CALMED - MHFU_MONSTER_NOTICED, "kind order is event order");

static volatile mhfu_monster_events_t *g_block;

extern "C" const char *const mhfu_monster_event_names[] = {
    MHFU_MONSTER_EVENT_KIND_NAMES, 0,
};
static_assert(sizeof(mhfu_monster_event_names) / sizeof(mhfu_monster_event_names[0]) - 1
              == MHFU_MONSTER_KINDS, "a name per kind");

/* --- the step side ----------------------------------------------------------------------- */

/* the player's bit in a monster's AWARE */
static uint8_t player_bit(void)
{
    return (uint8_t)(1u << (mhfu_mem_read_u16(MHFU_PLAYER_ENTITY + MHFU_ENTITY_HUNTER_INDEX) & 7));
}

/* EYE_UPDATE's rule for the player and this monster: the yellow eye beside the name */
static uint8_t in_combat(uint32_t ent, uint8_t aware)
{
    return mhfu_mem_read_u8(ent + MHFU_ENTITY_COMBAT_MODE) == 1
        && (aware & player_bit())
        && mhfu_mem_read_u16(ent + MHFU_ENTITY_SECTION)
               == mhfu_mem_read_u16(MHFU_PLAYER_ENTITY + MHFU_ENTITY_SECTION)
        && (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & CAUSE_FLAG)
        && mhfu_mem_read_u8(ent + MHFU_ENTITY_MAIN_STATE) != DEAD;
}

extern "C" int mhfu_monster_state(uint32_t ent, mhfu_monster_state_t *out)
{
    uint8_t *bytes = (uint8_t *)out;
    for (unsigned byte = 0; byte < sizeof(*out); byte++) bytes[byte] = 0;
    if (!ent) return 0;
    uint8_t aware = mhfu_mem_read_u8(ent + MHFU_ENTITY_AWARE);
    out->aware = (aware & player_bit()) != 0;
    out->combat = in_combat(ent, aware);
    out->main_state = mhfu_mem_read_u8(ent + MHFU_ENTITY_MAIN_STATE);
    out->sub_state = mhfu_mem_read_u8(ent + MHFU_ENTITY_SUB_STATE);
    out->dead = out->main_state == DEAD;
    out->noticing = out->aware && !mhfu_mem_read_u8(ent + MHFU_ENTITY_COMBAT_MODE) && !out->dead;
    out->flinched = mhfu_mem_read_u8(ent + MHFU_ENTITY_FLINCH_MASK);
    out->severed = (mhfu_mem_read_u8(ent + MHFU_ENTITY_SEVERED) & TAIL_BIT) != 0;
    out->broken = mhfu_mem_read_u16(ent + MHFU_ENTITY_BROKEN);
    return 1;
}

static volatile mhfu_monster_watch_t *watch_of(uint32_t ent, int *fresh)
{
    *fresh = 0;
    volatile mhfu_monster_watch_t *watch = 0;
    for (int slot = 0; slot < MHFU_MONSTER_EVENT_WATCH; slot++) {
        if (g_block->watch[slot].entity == ent) return &g_block->watch[slot];
        if (!watch || g_block->watch[slot].frames < watch->frames) watch = &g_block->watch[slot];   /* free, else least seen */
    }
    watch->entity = ent;
    watch->frames = 0;
    *fresh = 1;
    return watch;
}

static void put(volatile mhfu_monster_watch_t *watch, uint32_t ent, uint8_t kind, uint8_t part,
                uint16_t data, uint32_t usec)
{
    watch->edges = (uint16_t)(watch->edges | (1u << kind));
    if (g_block->head - g_block->tail >= MHFU_MONSTER_EVENT_RING) {
        g_block->dropped++;
        return;
    }
    volatile mhfu_monster_event_t *record = &g_block->ring[g_block->head % MHFU_MONSTER_EVENT_RING];
    record->entity = ent;
    record->frame = watch->frames;
    record->usec = usec;
    record->kind = kind;
    record->part = part;
    record->main_state = mhfu_mem_read_u8(ent + MHFU_ENTITY_MAIN_STATE);
    record->sub_state = mhfu_mem_read_u8(ent + MHFU_ENTITY_SUB_STATE);
    record->data = data;
    record->_pad = 0;
    g_block->head++;
}

static uint8_t lowest(uint16_t bits)
{
    for (uint8_t bit = 0; bit < 16; bit++)
        if (bits & (1u << bit)) return bit;
    return MHFU_MONSTER_NO_PART;
}

/* The BREAK_TABLE row of the species' part, or 0: PART_BREAK walks the table to its zero row. The
 * species is compared as the row has it, which for a claimed number is its family's. */
static uint32_t break_row(uint8_t species, uint8_t part)
{
    for (int row_index = 0; row_index < MHFU_BREAK_TABLE_COUNT; row_index++) {
        const uint32_t row = MHFU_BREAK_TABLE + (uint32_t)row_index * MHFU_BREAK_ROW_SIZE;
        const uint8_t row_species = mhfu_mem_read_u8(row + MHFU_BREAK_ROW_SPECIES);
        if (!row_species) break;
        if (row_species == species && mhfu_mem_read_u8(row + MHFU_BREAK_ROW_PART) == part) return row;
    }
    return 0;
}

extern "C" uint16_t mhfu_monster_events_frame(uint32_t ent, int stale, uint8_t *parts,
                                              uint8_t *broke)
{
    if (parts) *parts = 0;
    if (broke) *broke = 0;
    if (!g_block || !ent) return 0;
    int fresh;
    volatile mhfu_monster_watch_t *watch = watch_of(ent, &fresh);
    watch->frames++;
    watch->edges = 0;
    uint8_t aware = mhfu_mem_read_u8(ent + MHFU_ENTITY_AWARE);
    uint8_t combat = in_combat(ent, aware);
    uint8_t severed = (uint8_t)(mhfu_mem_read_u8(ent + MHFU_ENTITY_SEVERED) & TAIL_BIT);
    uint8_t enraged = (mhfu_mem_read_u32(ent + MHFU_ENTITY_FLAGS) & MHFU_MONSTER_FLAG_ENRAGED) != 0;
    uint16_t broken = mhfu_mem_read_u16(ent + MHFU_ENTITY_BROKEN);
    uint8_t flinched = stale ? 0 : mhfu_mem_read_u8(ent + MHFU_ENTITY_FLINCH_MASK);
    if (parts) *parts = flinched;
    if (!fresh) {
        uint32_t usec = mhfu_usec();
        uint8_t part = lowest(flinched);
        if (aware & ~watch->aware & player_bit())
            put(watch, ent, MHFU_MONSTER_NOTICED, MHFU_MONSTER_NO_PART, aware, usec);
        if (combat != watch->combat)
            put(watch, ent, combat ? MHFU_MONSTER_COMBAT_ENTERED : MHFU_MONSTER_COMBAT_LEFT,
                MHFU_MONSTER_NO_PART, combat, usec);
        if (flinched) put(watch, ent, MHFU_MONSTER_FLINCH, part, flinched, usec);
        /* PART_BREAK's rule: a flinched part whose count reached its row's broke, the event's
         * data the row's BREAK_ID bit. The count only grows, so it is once per part */
        uint8_t broke_now = 0;
        uint16_t claimed = 0;
        const uint8_t species =
            (uint8_t)mhfu_own_species_family(mhfu_mem_read_u8(ent + MHFU_ENTITY_SPECIES));
        for (uint8_t part_index = 0; flinched && part_index < 8; part_index++) {
            if (!((flinched >> part_index) & 1)) continue;
            const uint32_t row = break_row(species, part_index);
            const uint32_t count_at = ent + MHFU_ENTITY_FLINCH_PARTS
                                    + part_index * MHFU_FLINCH_PART_SIZE + MHFU_FLINCH_PART_COUNT;
            if (!row || mhfu_mem_read_u8(count_at) != mhfu_mem_read_u8(row + MHFU_BREAK_ROW_COUNT))
                continue;
            const uint16_t id = mhfu_mem_read_u16(row + MHFU_BREAK_ROW_BREAK_ID);
            const uint16_t bit = id < 16 ? (uint16_t)(1u << id) : 0;
            put(watch, ent, MHFU_MONSTER_PART_BROKEN, part_index, bit, usec);
            broke_now |= (uint8_t)(1u << part_index);
            claimed |= bit;
        }
        /* a break the table does not explain */
        const uint16_t fresh_bits = (uint16_t)(broken & ~watch->broken & ~claimed);
        if (fresh_bits) {
            put(watch, ent, MHFU_MONSTER_PART_BROKEN, part, fresh_bits, usec);
            if (part < 8) broke_now |= (uint8_t)(1u << part);
        }
        if (broke) *broke = broke_now;
        if (severed && !watch->severed)
            put(watch, ent, MHFU_MONSTER_TAIL_CUT, MHFU_MONSTER_NO_PART,
                mhfu_mem_read_u8(ent + MHFU_ENTITY_SEVER_COUNT), usec);
        if (enraged != watch->enraged)
            put(watch, ent, enraged ? MHFU_MONSTER_ENRAGED : MHFU_MONSTER_CALMED,
                MHFU_MONSTER_NO_PART, enraged, usec);
    }
    watch->aware = aware;
    watch->combat = combat;
    watch->severed = severed;
    watch->enraged = enraged;
    watch->broken = broken;
    return watch->edges;
}

/* --- the poll side ----------------------------------------------------------------------- */

extern "C" void mhfu_monster_events_drain(void)
{
    if (!g_block) return;
    while (g_block->tail != g_block->head) {
        mhfu_monster_event_ctx_t context;
        const volatile mhfu_monster_event_t *record = &g_block->ring[g_block->tail % MHFU_MONSTER_EVENT_RING];
        context.ev.entity = record->entity;
        context.ev.frame = record->frame;
        context.ev.usec = record->usec;
        context.ev.kind = record->kind;
        context.ev.part = record->part;
        context.ev.main_state = record->main_state;
        context.ev.sub_state = record->sub_state;
        context.ev.data = record->data;
        context.ev._pad = 0;
        g_block->tail++;
        if (context.ev.kind < MHFU_MONSTER_NOTICED || context.ev.kind > MHFU_MONSTER_KINDS) continue;
        context.event_id = (mhfu_event_id_t)(MHFU_EVENT_BIGMONSTER_NOTICED + context.ev.kind - 1);
        context.delay = mhfu_usec() - context.ev.usec;
        mhfu_event_fire(context.event_id, &context);
    }
}

extern "C" const volatile mhfu_monster_events_t *mhfu_monster_events(void) { return g_block; }

static void reset(void)
{
    for (int slot = 0; slot < MHFU_MONSTER_EVENT_WATCH; slot++) {
        g_block->watch[slot].entity = 0;
        g_block->watch[slot].frames = 0;
    }
    g_block->tail = g_block->head;
}

static void on_quest(const mhfu_event_ctx_t *ctx)
{
    (void)ctx;
    reset();
}

#ifndef MHFU_HOST
extern "C" int mhfu_monster_events_init(void)
{
    if (g_block) return 0;
    SceUID block = sceKernelAllocPartitionMemory(2, OWNER, PSP_SMEM_Low,
                                               sizeof(mhfu_monster_events_t) + 64, 0);
    if (block < 0) {
        mhfu_log("[%s] partition alloc FAILED (%d)", OWNER, (int)block);
        return -1;
    }
    uintptr_t address = ((uintptr_t)sceKernelGetBlockHeadAddr(block) + 63) & ~(uintptr_t)63;
    g_block = (volatile mhfu_monster_events_t *)address;
    volatile uint8_t *bytes = (volatile uint8_t *)g_block;
    for (unsigned byte = 0; byte < sizeof(mhfu_monster_events_t); byte++) bytes[byte] = 0;
    g_block->magic = MAGIC;
    if (mhfu_on_quest_beginning(on_quest, 0, OWNER) != MHFU_HOOK_OK)
        mhfu_log("[%s] quest event registration failed", OWNER);
    mhfu_log("[%s] block @0x%08X", OWNER, (unsigned)address);
    return 0;
}
#else
static mhfu_monster_events_t g_host_block;
extern "C" int mhfu_monster_events_init(void)
{
    g_block = &g_host_block;
    volatile uint8_t *bytes = (volatile uint8_t *)g_block;
    for (unsigned byte = 0; byte < sizeof(mhfu_monster_events_t); byte++) bytes[byte] = 0;
    g_block->magic = MAGIC;
    return 0;
}
extern "C" void mhfu_monster_events_host_quest(void) { on_quest(0); }
#endif
