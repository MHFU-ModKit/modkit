/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Quest monster list (mhfu/quest.h): read, retag and grow the active quest's big monsters, and
 * the buildTargets wrapper that fires MHFU_EVENT_QUEST_TARGETS_BUILDING.
 *
 * The list is rows (waves), each with a header of four species and records back to back up to a
 * species of -1. The k-th record of a row goes into target group k.
 */
#include "mhfu/quest.h"
#include "mhfu/own_species.h"
#include "mhfu/call.h"
#include "mhfu/hooks.h"
#include "mhfu/memory.h"
#include "mhfu/log.h"
#include "addresses.gen.h"
#include "internal.h"
#include "hooks.gen.h"

#define OWNER "mhfu_quest"

#define ROWS_MAX     16                  /* bounds for a list that is not one */
#define RECORDS_MAX  8
#define RECORD_END   0xFFFFu
#define ROW_MONSTERS ((int)MHFU_QUEST_TARGETS_COUNT)
#define NO_OVERLAY   0xFFFFu
/* The second word of the engine's species -> overlay function: li v1, 0x53. The first one may
 * hold the emulator's block marker. */
#define OVERLAY_FN_WORD 0x24030053u

/* The scratch: a tag, the grown row (its records and the end), the row's header. */
#define SCRATCH_TAG    0x51534D4Du   /* the scratch is ours, from this quest or an earlier one */
#define SCRATCH_ROW    0x10u
#define SCRATCH_END    (SCRATCH_ROW + MHFU_QUEST_TARGETS_COUNT * MHFU_QUEST_RECORD_SIZE)
#define SCRATCH_HEADER (SCRATCH_END + 4u)
#define SCRATCH_BYTES  (SCRATCH_HEADER + MHFU_QUEST_MONSTER_HEADER_SIZE)
static_assert(MHFU_QUEST_DATA_SCRATCH + SCRATCH_BYTES <= MHFU_QUEST_DATA_SIZE,
              "the scratch ends inside the quest buffer");

/* The flags of an objective that names a monster to hunt. The engine sets 0x10 in the main
 * copies; a sub-objective keeps the file's flags. */
#define GOAL_KILL        0x0011u
#define GOAL_KILL_MASK   0x0011u
#define GOAL_WEAKEN      0x8014u
#define SUB_GOAL_KILL    1u

static uint32_t list_a(mhfu_quest_t quest)
{
    if (!mhfu_mem_valid(quest)) return 0;
    uint32_t rec_base = mhfu_mem_read_u32(quest + MHFU_QUEST_RECORDS);
    if (!mhfu_mem_valid(rec_base)) return 0;
    uint32_t list_start = rec_base + mhfu_mem_read_u32(rec_base + MHFU_QUEST_DATA_LIST_A);
    return mhfu_mem_valid(list_start) ? list_start : 0;
}

static uint32_t species_at(uint32_t record) { return mhfu_mem_read_u16(record) & 0xFF; }

/* visit(node) for every row until it returns true. */
template <typename Visit> static void each_row(mhfu_quest_t quest, Visit visit)
{
    uint32_t node = list_a(quest);
    if (!node) return;
    for (int row = 0; row < ROWS_MAX; row++, node += MHFU_QUEST_LIST_NODE_SIZE)
        if (!mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER) || visit(node)) return;
}

/* The k-th record of the row at node, or 0. */
static uint32_t row_record(mhfu_quest_t quest, uint32_t node, int place)
{
    uint32_t offset = mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_RECORD);
    if (!offset) return 0;
    uint32_t record = mhfu_mem_read_u32(quest + MHFU_QUEST_RECORDS) + offset;
    for (int before = 0; before <= place && before < RECORDS_MAX; before++) {
        if (mhfu_mem_read_u16(record + (uint32_t)before * MHFU_QUEST_RECORD_SIZE) == RECORD_END)
            return 0;
    }
    return place < RECORDS_MAX ? record + (uint32_t)place * MHFU_QUEST_RECORD_SIZE : 0;
}

/* visit(record) for every monster of every row. */
template <typename Visit> static void each_monster(mhfu_quest_t quest, Visit visit)
{
    each_row(quest, [&](uint32_t node) {
        uint32_t record;
        for (int place = 0; (record = row_record(quest, node, place)) != 0; place++) visit(record);
        return false;
    });
}

/* A quest start loads one species overlay for a wave, so two monsters of it may need at most one
 * between them: with two the second one's AI script is empty and the game hangs. */
static int one_overlay(const uint32_t *species, int count)
{
    uint32_t file = NO_OVERLAY, owner = 0;
    for (int place = 0; place < count; place++) {
        uint32_t needed = mhfu_call(MHFU_SPECIES_OVERLAY_FILE,
                                  (uint32_t)mhfu_own_species_family(species[place])) & 0xFFFFu;
        if (needed == NO_OVERLAY) continue;
        if (file != NO_OVERLAY && needed != file) {
            mhfu_log("[quest] 0x%02x and 0x%02x need two AI overlays in one wave; nothing changed",
                     (unsigned)owner, (unsigned)species[place]);
            return 0;
        }
        file = needed;
        owner = species[place];
    }
    return 1;
}

/* The function is game_task's, which runs the quest begin. */
static int overlay_known(void)
{
    if (mhfu_mem_read_u32(MHFU_SPECIES_OVERLAY_FILE + 4) == OVERLAY_FN_WORD) return 1;
    mhfu_log("[quest] no quest is being built; the list is left as it is");
    return 0;
}

/* The species of the row at node, up to RECORDS_MAX. */
static int row_species(mhfu_quest_t quest, uint32_t node, uint32_t *species)
{
    int count = 0;
    uint32_t record;
    while (count < RECORDS_MAX && (record = row_record(quest, node, count)) != 0)
        species[count++] = species_at(record);
    return count;
}

/* 0 when a wave would need two overlays once old_species is new_species. */
static int replace_fits(mhfu_quest_t quest, uint32_t old_species, uint32_t new_species)
{
    int fits = 1;
    each_row(quest, [&](uint32_t node) {
        uint32_t species[RECORDS_MAX];
        int count = row_species(quest, node, species), changes = 0;
        for (int place = 0; place < count; place++) {
            if (species[place] != old_species) continue;
            species[place] = new_species;
            changes = 1;
        }
        if (changes) fits = one_overlay(species, count);
        return !fits;
    });
    return fits;
}

/* The index-th objective at entries if it hunts species, else 0. */
static uint32_t hunting(uint32_t entries, int index, int sub, uint32_t species)
{
    uint32_t entry = entries + (uint32_t)index * MHFU_QUEST_OBJECTIVE_SIZE;
    uint32_t flags = mhfu_mem_read_u32(entry + MHFU_QUEST_OBJECTIVE_FLAGS);
    int hunts = sub ? flags == SUB_GOAL_KILL
                    : (flags & GOAL_KILL_MASK) == GOAL_KILL || (flags & GOAL_WEAKEN) == GOAL_WEAKEN;
    return hunts && mhfu_mem_read_u16(entry + MHFU_QUEST_OBJECTIVE_EM_ID) == species ? entry : 0;
}

static int hunted(uint32_t entries, int sub, uint32_t species)
{
    int found = 0;
    for (int index = 0; index < (int)MHFU_QUEST_OBJECTIVES_COUNT; index++)
        found |= hunting(entries, index, sub, species) != 0;
    return found;
}

/* A kill counts for every objective that names the species, so two of them may not become one. */
static int objectives_stay_apart(mhfu_quest_t quest, uint32_t old_species, uint32_t new_species)
{
    const uint32_t main = quest + MHFU_QUEST_OBJECTIVES, sub = quest + MHFU_QUEST_SUB_OBJECTIVES;
    if (!(hunted(main, 0, old_species) && hunted(main, 0, new_species))
        && !(hunted(sub, 1, old_species) && hunted(sub, 1, new_species))) return 1;
    mhfu_log("[quest] the quest hunts 0x%02x and 0x%02x; nothing changed", (unsigned)old_species,
             (unsigned)new_species);
    return 0;
}

static void retag_entries(uint32_t entries, int sub, uint32_t old_species, uint32_t new_species)
{
    for (int index = 0; index < (int)MHFU_QUEST_OBJECTIVES_COUNT; index++)
        if (uint32_t entry = hunting(entries, index, sub, old_species))
            mhfu_mem_write_u16(entry + MHFU_QUEST_OBJECTIVE_EM_ID, (uint16_t)new_species);
}

/* The quest begin has copied the objectives before buildTargets, so the copies are what counts.
 * The other kinds name an item in EM_ID. */
static void retag_objectives(mhfu_quest_t quest, uint32_t old_species, uint32_t new_species)
{
    retag_entries(quest + MHFU_QUEST_OBJECTIVES, 0, old_species, new_species);
    retag_entries(quest + MHFU_QUEST_OBJECTIVES_BASE, 0, old_species, new_species);
    retag_entries(quest + MHFU_QUEST_SUB_OBJECTIVES, 1, old_species, new_species);
}

/* 0 when something else wrote the scratch; else it is ours and clear. */
static int claim_scratch(uint32_t scratch)
{
    int ours = mhfu_mem_read_u32(scratch) == SCRATCH_TAG;
    for (uint32_t offset = 0; !ours && offset < SCRATCH_BYTES; offset += 4)
        if (mhfu_mem_read_u32(scratch + offset) != 0) return 0;
    for (uint32_t offset = 0; offset < SCRATCH_BYTES; offset += 4)
        mhfu_mem_write_u32(scratch + offset, 0);
    mhfu_mem_write_u32(scratch, SCRATCH_TAG);
    return 1;
}

static int is_species(mhfu_monster_type_t id) { return (int)id > 0 && (int)id <= 0xFF; }

/* --- public API --- */

extern "C" int mhfu_quest_monster_count(mhfu_quest_t quest)
{
    int count = 0;
    each_monster(quest, [&](uint32_t) { count++; });
    return count;
}

extern "C" int mhfu_quest_has(mhfu_quest_t quest, mhfu_monster_type_t id)
{
    int found = 0;
    each_monster(quest, [&](uint32_t record) { found |= species_at(record) == (uint32_t)id; });
    return found;
}

extern "C" int mhfu_quest_first_monster(mhfu_quest_t quest)
{
    int first = -1;
    each_monster(quest, [&](uint32_t record) {
        if (first < 0) first = (int)species_at(record);
    });
    return first;
}

/* The own number joins a quest only once the game is ready for it. */
static int own_fits(uint32_t species)
{
    if (species != MHFU_OWN_SPECIES || mhfu_own_species_ready()) return 1;
    mhfu_log("[quest] 0x%02x is not ready (no claim, refused, or claimed after the quest's code"
             " was read); the list is left as it is", (unsigned)species);
    return 0;
}

extern "C" mhfu_hook_rc_t mhfu_quest_replace_monster(mhfu_quest_t quest,
                                                     mhfu_monster_type_t from_species,
                                                     mhfu_monster_type_t to_species)
{
    if (!is_species(to_species) || !overlay_known() || !own_fits((uint32_t)to_species))
        return MHFU_HOOK_BADARG;
    const uint32_t old_species = (uint32_t)from_species, new_species = (uint32_t)to_species;
    if (!replace_fits(quest, old_species, new_species)
        || !objectives_stay_apart(quest, old_species, new_species)) return MHFU_HOOK_BADARG;
    int replaced = 0;
    each_monster(quest, [&](uint32_t record) {
        if (species_at(record) != old_species) return;
        mhfu_mem_write_u16(record + MHFU_QUEST_RECORD_EM_ID, (uint16_t)new_species);
        replaced++;
    });
    if (!replaced) return MHFU_HOOK_BADARG;

    each_row(quest, [&](uint32_t node) {
        uint32_t header = mhfu_mem_read_u32(quest + MHFU_QUEST_RECORDS)
                          + mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER);
        for (uint32_t slot = 0; slot < MHFU_QUEST_MONSTER_HEADER_EM_IDS_COUNT; slot++) {
            uint32_t cell = header + MHFU_QUEST_MONSTER_HEADER_EM_IDS + 4 * slot;
            if (mhfu_mem_read_u32(cell) == old_species) mhfu_mem_write_u32(cell, new_species);
        }
        return false;
    });
    retag_objectives(quest, old_species, new_species);
    mhfu_log("[quest] replaced %d of 0x%02x -> 0x%02x", replaced, (unsigned)old_species,
             (unsigned)new_species);
    return MHFU_HOOK_OK;
}

/* A row's records lie back to back, so the grown first row moves to the scratch. */
extern "C" mhfu_hook_rc_t mhfu_quest_add_monster(mhfu_quest_t quest, mhfu_monster_type_t id,
                                                 float x, float z)
{
    if (!is_species(id) || !overlay_known() || !own_fits((uint32_t)id)) return MHFU_HOOK_BADARG;
    uint32_t node = list_a(quest);
    if (!node || !mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER)) return MHFU_HOOK_BADARG;
    int held = 0;
    while (row_record(quest, node, held)) held++;
    if (!held) return MHFU_HOOK_BADARG;
    if (held >= ROW_MONSTERS) {
        mhfu_log("[quest] add: the row holds %d monsters; no room for another", held);
        return MHFU_HOOK_NOSPACE;
    }

    uint32_t species[RECORDS_MAX + 1];
    int count = row_species(quest, node, species);
    species[count++] = (uint32_t)id;
    if (!one_overlay(species, count)) return MHFU_HOOK_BADARG;

    uint32_t rec_base = mhfu_mem_read_u32(quest + MHFU_QUEST_RECORDS);
    uint32_t scratch = rec_base + MHFU_QUEST_DATA_SCRATCH;
    uint32_t first = row_record(quest, node, 0);
    if (!claim_scratch(scratch)) {
        mhfu_log("[quest] add: the scratch is in use; the quest's data is left as it is");
        return MHFU_HOOK_NOSPACE;
    }

    /* the row's records, then a clone of the first with the new species */
    uint32_t added = scratch + SCRATCH_ROW + (uint32_t)held * MHFU_QUEST_RECORD_SIZE;
    for (uint32_t offset = 0; offset < (uint32_t)held * MHFU_QUEST_RECORD_SIZE; offset += 4)
        mhfu_mem_write_u32(scratch + SCRATCH_ROW + offset, mhfu_mem_read_u32(first + offset));
    for (uint32_t offset = 0; offset < MHFU_QUEST_RECORD_SIZE; offset += 4)
        mhfu_mem_write_u32(added + offset, mhfu_mem_read_u32(first + offset));
    mhfu_mem_write_u16(added + MHFU_QUEST_RECORD_EM_ID, (uint16_t)id);
    if (x != 0.0f) mhfu_mem_write_f32(added + MHFU_QUEST_RECORD_SPAWN_X, x);
    if (z != 0.0f) mhfu_mem_write_f32(added + MHFU_QUEST_RECORD_SPAWN_Z, z);
    mhfu_mem_write_u16(added + MHFU_QUEST_RECORD_SIZE, RECORD_END);

    uint32_t header = scratch + SCRATCH_HEADER + MHFU_QUEST_MONSTER_HEADER_EM_IDS;
    for (uint32_t slot = 0; slot < MHFU_QUEST_MONSTER_HEADER_EM_IDS_COUNT; slot++) {
        mhfu_mem_write_u32(header + 4 * slot, slot < (uint32_t)count ? species[slot] : 0xFFFFFFFFu);
    }

    mhfu_mem_write_u32(node + MHFU_QUEST_LIST_NODE_HEADER, MHFU_QUEST_DATA_SCRATCH + SCRATCH_HEADER);
    mhfu_mem_write_u32(node + MHFU_QUEST_LIST_NODE_RECORD, MHFU_QUEST_DATA_SCRATCH + SCRATCH_ROW);
    mhfu_log("[quest] added 0x%02x: the first row is at 0x%08X", (unsigned)id,
             (unsigned)(scratch + SCRATCH_ROW));
    return MHFU_HOOK_OK;
}

/* --- the buildTargets wrapper; buildTargets(quest a0, 2) --- */

static void targets_pre(mhfu_regs_t *regs)
{
    mhfu_quest_ctx_t ctx;
    ctx.event_id = MHFU_EVENT_QUEST_TARGETS_BUILDING;
    ctx.quest    = mhfu_mem_valid(regs->a0) ? regs->a0 : 0;
    mhfu_event_fire(MHFU_EVENT_QUEST_TARGETS_BUILDING, &ctx);
    /* behind the handlers, which may have put the number in the list */
    mhfu_own_species_note_quest(ctx.quest
                                && mhfu_quest_has(ctx.quest, (mhfu_monster_type_t)MHFU_OWN_SPECIES));
}

/* The registry calls this once, for the first QUEST_TARGETS_BUILDING subscriber. The call site
 * is EBOOT code, so the wrapper is queued for the JIT-cold title/menu window. */
extern "C" int mhfu_quest_install_targets(void)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .pre = targets_pre};
    mhfu_hook_rc_t status = mhfu_hook_install(MHFU_HOOK_BUILD_TARGETS, &target);
    mhfu_log("[quest] buildTargets wrapper %s (rc=%d)",
             status == MHFU_HOOK_OK ? "queued" : "FAILED", (int)status);
    return status;
}
