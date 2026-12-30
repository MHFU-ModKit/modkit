/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Quest monster list (mhfu/quest.h): read and retag the active quest's big monsters, and the
 * buildTargets wrapper that fires MHFU_EVENT_QUEST_TARGETS_BUILDING and finalises an ADD.
 */
#include "mhfu/quest.h"
#include "mhfu/hooks.h"
#include "mhfu/memory.h"
#include "mhfu/log.h"
#include "addresses.gen.h"
#include "internal.h"
#include "hooks.gen.h"

#define OWNER "mhfu_quest"

/* QUEST.RECORDS points at the parsed quest data (rec_base); its list A names the quest's big
 * monsters. Fabricated records and headers go in its free tail (data ends near +0x1B84). */

/* The species-specific QUEST_RECORD fields; only Tigrex is known. */
typedef struct {
    mhfu_monster_type_t id;
    uint8_t  model_index;
    uint32_t health;
    uint16_t rec_id;
    uint16_t flags;
} species_record_t;

static const species_record_t SPECIES[] = {
    { MHFU_MONSTER_TIGREX, 0x04, 0x6D, 0xF692, 0x0960 },
};

static const species_record_t *species_lookup(mhfu_monster_type_t id)
{
    for (unsigned index = 0; index < sizeof(SPECIES) / sizeof(SPECIES[0]); index++)
        if (SPECIES[index].id == id) return &SPECIES[index];
    return 0;
}

static uint32_t recbase(mhfu_quest_t quest) { return mhfu_mem_read_u32(quest + MHFU_QUEST_RECORDS); }

static uint32_t list_a(mhfu_quest_t quest)
{
    if (!mhfu_mem_valid(quest)) return 0;
    uint32_t rec_base = recbase(quest);
    if (!mhfu_mem_valid(rec_base)) return 0;
    uint32_t list_start = rec_base + mhfu_mem_read_u32(rec_base + MHFU_QUEST_DATA_LIST_A);
    return mhfu_mem_valid(list_start) ? list_start : 0;
}

/* Pending ADDs of the current build: group 0 keeps the quest's own monsters and each ADD
 * takes one more group, so the target array bounds them. */
#define MAX_PENDING_ADD  ((int)MHFU_QUEST_TARGETS_COUNT - 1)

/* The scratch: a tag, then a record and a mon-header per pending ADD. */
#define SCRATCH_TAG    0x51534D4Du   /* the scratch is ours, from this quest or an earlier one */
#define SCRATCH_SLOTS  0x10u
#define SCRATCH_STRIDE (MHFU_QUEST_RECORD_SIZE + MHFU_QUEST_MONSTER_HEADER_SIZE)
#define SCRATCH_BYTES  (SCRATCH_SLOTS + MAX_PENDING_ADD * SCRATCH_STRIDE)
static_assert(MHFU_QUEST_DATA_SCRATCH + SCRATCH_BYTES <= MHFU_QUEST_DATA_SIZE,
              "the scratch ends inside the quest buffer");

static volatile uint32_t g_add_quest = 0;
static volatile int      g_add_count = 0;
static volatile uint32_t g_add_record_abs[MAX_PENDING_ADD] = { 0 };  /* each fabricated record */
static volatile uint32_t g_add_id[MAX_PENDING_ADD]      = { 0 };

/* 0 when something else wrote the scratch. */
static int claim_scratch(uint32_t scratch)
{
    if (mhfu_mem_read_u32(scratch) == SCRATCH_TAG) return 1;
    for (uint32_t offset = 0; offset < SCRATCH_BYTES; offset += 4)
        if (mhfu_mem_read_u32(scratch + offset) != 0) return 0;
    mhfu_mem_write_u32(scratch, SCRATCH_TAG);
    return 1;
}

/* --- public API --- */

extern "C" int mhfu_quest_monster_count(mhfu_quest_t quest)
{
    uint32_t list_start = list_a(quest);
    if (!list_start) return 0;
    int count = 0;
    for (uint32_t node = list_start; mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER) != 0 && count < 8;
         node += MHFU_QUEST_LIST_NODE_SIZE) count++;
    return count;
}

extern "C" int mhfu_quest_has(mhfu_quest_t quest, mhfu_monster_type_t id)
{
    uint32_t list_start = list_a(quest), rec_base = recbase(quest);
    if (!list_start || !mhfu_mem_valid(rec_base)) return 0;
    for (uint32_t node = list_start; mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER) != 0; node += MHFU_QUEST_LIST_NODE_SIZE) {
        uint32_t record_offset = mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_RECORD);
        if (record_offset && (mhfu_mem_read_u16(rec_base + record_offset) & 0xFF) == (uint16_t)id) return 1;
    }
    return 0;
}

extern "C" int mhfu_quest_first_monster(mhfu_quest_t quest)
{
    uint32_t list_start = list_a(quest), rec_base = recbase(quest);
    if (!list_start || !mhfu_mem_valid(rec_base)) return -1;
    uint32_t record_offset = mhfu_mem_read_u32(list_start + MHFU_QUEST_LIST_NODE_RECORD);
    if (!record_offset) return -1;
    return (int)(mhfu_mem_read_u16(rec_base + record_offset) & 0xFF);
}

extern "C" mhfu_hook_rc_t mhfu_quest_replace_monster(mhfu_quest_t quest,
                                                     mhfu_monster_type_t from_species,
                                                     mhfu_monster_type_t to_species)
{
    const species_record_t *species_info = species_lookup(to_species);
    if (!species_info) { mhfu_log("[quest] replace: species 0x%02x record layout unknown",
                        (unsigned)to_species); return MHFU_HOOK_BADARG; }
    uint32_t list_start = list_a(quest), rec_base = recbase(quest);
    if (!list_start || !mhfu_mem_valid(rec_base)) return MHFU_HOOK_BADARG;

    for (uint32_t node = list_start; mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER) != 0; node += MHFU_QUEST_LIST_NODE_SIZE) {
        uint32_t header_offset = mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER);
        uint32_t record_offset = mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_RECORD);
        if (!record_offset) continue;
        uint32_t rec = rec_base + record_offset;
        if ((mhfu_mem_read_u16(rec) & 0xFF) != (uint16_t)from_species) continue;
        mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_EM_ID, (uint16_t)to_species);
        mhfu_mem_write_u8 (rec + MHFU_QUEST_RECORD_MODEL, species_info->model_index);
        mhfu_mem_write_u32(rec + MHFU_QUEST_RECORD_HP_PERCENT, species_info->health);
        mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_ID, species_info->rec_id);
        mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_FLAGS, species_info->flags);
        mhfu_mem_write_u16(rec_base + header_offset + MHFU_QUEST_MONSTER_HEADER_EM_ID, (uint16_t)to_species);
        mhfu_log("[quest] replaced 0x%02x -> 0x%02x", (unsigned)from_species, (unsigned)to_species);
        return MHFU_HOOK_OK;
    }
    return MHFU_HOOK_BADARG;
}

/* Called from a MHFU_EVENT_QUEST_TARGETS_BUILDING subscriber: fabricates a record and
 * mon-header in rec_base's tail and appends a list-A node, so the loading screen loads the
 * model natively; the postfix then gives it its own target group. */
extern "C" mhfu_hook_rc_t mhfu_quest_add_monster(mhfu_quest_t quest, mhfu_monster_type_t id,
                                                 float x, float z)
{
    const species_record_t *species_info = species_lookup(id);
    if (!species_info) { mhfu_log("[quest] add: species 0x%02x layout unknown", (unsigned)id);
               return MHFU_HOOK_BADARG; }
    uint32_t list_start = list_a(quest), rec_base = recbase(quest);
    if (!list_start || !mhfu_mem_valid(rec_base)) return MHFU_HOOK_BADARG;

    /* The prefix clears g_add_quest each build; bind the pending list to this quest. */
    if (g_add_quest != quest) { g_add_quest = quest; g_add_count = 0; }
    int slot = g_add_count;
    if (slot >= MAX_PENDING_ADD) {
        mhfu_log("[quest] add: the quest holds %d target groups; no room for another",
                 (int)MHFU_QUEST_TARGETS_COUNT);
        return MHFU_HOOK_NOSPACE;
    }

    /* the quest's first big monster is the template */
    uint32_t src = 0;
    for (uint32_t node = list_start; mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_HEADER) != 0; node += MHFU_QUEST_LIST_NODE_SIZE) {
        uint32_t record_offset = mhfu_mem_read_u32(node + MHFU_QUEST_LIST_NODE_RECORD);
        if (record_offset) { src = rec_base + record_offset; break; }
    }
    if (!src) return MHFU_HOOK_BADARG;

    if (!claim_scratch(rec_base + MHFU_QUEST_DATA_SCRATCH)) {
        mhfu_log("[quest] add: the scratch is in use; the quest's data is left as it is");
        return MHFU_HOOK_NOSPACE;
    }
    uint32_t rec_off = MHFU_QUEST_DATA_SCRATCH + SCRATCH_SLOTS + (uint32_t)slot * SCRATCH_STRIDE;
    uint32_t hdr_off = rec_off + MHFU_QUEST_RECORD_SIZE;
    uint32_t rec = rec_base + rec_off;
    uint32_t hdr = rec_base + hdr_off;

    /* clone the record, then retag the species fields */
    for (uint32_t offset = 0; offset < MHFU_QUEST_RECORD_SIZE; offset += 4)
        mhfu_mem_write_u32(rec + offset, mhfu_mem_read_u32(src + offset));
    mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_EM_ID, (uint16_t)id);
    mhfu_mem_write_u8 (rec + MHFU_QUEST_RECORD_MODEL, species_info->model_index);
    mhfu_mem_write_u32(rec + MHFU_QUEST_RECORD_HP_PERCENT, species_info->health);
    mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_ID, species_info->rec_id);
    mhfu_mem_write_u16(rec + MHFU_QUEST_RECORD_FLAGS, species_info->flags);
    if (x != 0.0f) mhfu_mem_write_f32(rec + MHFU_QUEST_RECORD_SPAWN_X, x);
    if (z != 0.0f) mhfu_mem_write_f32(rec + MHFU_QUEST_RECORD_SPAWN_Z, z);

    /* mon-header { u16 emId; u16 0; u8 0xFF x12 } */
    mhfu_mem_write_u32(hdr + MHFU_QUEST_MONSTER_HEADER_EM_ID, (uint32_t)id);
    mhfu_mem_write_u32(hdr + MHFU_QUEST_MONSTER_HEADER_FILL, 0xFFFFFFFFu);
    mhfu_mem_write_u32(hdr + MHFU_QUEST_MONSTER_HEADER_FILL + 4, 0xFFFFFFFFu);
    mhfu_mem_write_u32(hdr + MHFU_QUEST_MONSTER_HEADER_FILL + 8, 0xFFFFFFFFu);

    /* append a node over the end marker, then re-terminate */
    uint32_t end = list_start;
    while (mhfu_mem_read_u32(end + MHFU_QUEST_LIST_NODE_HEADER) != 0) end += MHFU_QUEST_LIST_NODE_SIZE;
    mhfu_mem_write_u32(end + MHFU_QUEST_LIST_NODE_FLAG, 1);
    mhfu_mem_write_u32(end + MHFU_QUEST_LIST_NODE_RESERVED, 0);
    mhfu_mem_write_u32(end + MHFU_QUEST_LIST_NODE_HEADER, hdr_off);
    mhfu_mem_write_u32(end + MHFU_QUEST_LIST_NODE_RECORD, rec_off);
    mhfu_mem_write_u32(end + MHFU_QUEST_LIST_NODE_SIZE + MHFU_QUEST_LIST_NODE_HEADER, 0);   /* new END */

    g_add_record_abs[slot] = rec;
    g_add_id[slot]      = (uint32_t)id;
    g_add_count             = slot + 1;

    mhfu_log("[quest] add 0x%02x queued: record @0x%08X", (unsigned)id, (unsigned)rec);
    return MHFU_HOOK_OK;
}

/* --- the buildTargets wrapper; buildTargets(quest a0, 2) --- */

static void targets_pre(mhfu_regs_t *regs)
{
    g_add_quest = 0;             /* arm fresh each build */
    g_add_count = 0;
    mhfu_quest_ctx_t ctx;
    ctx.event_id = MHFU_EVENT_QUEST_TARGETS_BUILDING;
    ctx.quest    = mhfu_mem_valid(regs->a0) ? regs->a0 : 0;
    mhfu_event_fire(MHFU_EVENT_QUEST_TARGETS_BUILDING, &ctx);
}

/* buildTargets put every list-A monster in group 0. Keep group 0 at count 1, give each
 * pending ADD a group of its own and set the group count to 1 + n, as a native quest does;
 * each group gets its own engine manager, so each added monster can deal damage. */
static void targets_post(mhfu_regs_t *regs)
{
    uint32_t quest = regs->a0;
    if (!g_add_quest || g_add_quest != quest || !mhfu_mem_valid(quest)) return;
    int count = g_add_count;
    if (count <= 0) { g_add_quest = 0; return; }
    if (count > MAX_PENDING_ADD) count = MAX_PENDING_ADD;
    uint32_t targets_base = quest + MHFU_QUEST_TARGETS;

    mhfu_mem_write_u16(targets_base + MHFU_QUEST_TARGET_COUNT, 1);
    for (int group = 0; group < count; group++) {
        uint32_t target = targets_base + (uint32_t)(group + 1) * MHFU_QUEST_TARGET_SIZE;
        mhfu_mem_write_u32(target + MHFU_QUEST_TARGET_RECORD, g_add_record_abs[group]);
        mhfu_mem_write_u32(target + MHFU_QUEST_TARGET_EM_ID, g_add_id[group]);
        mhfu_mem_write_u8 (target + MHFU_QUEST_TARGET_MEMBER_FLAGS, 1);
        mhfu_mem_write_u16(target + MHFU_QUEST_TARGET_COUNT, 1);
    }
    mhfu_mem_write_u32(quest + MHFU_QUEST_GROUP_COUNT, (uint32_t)(1 + count));

    mhfu_log("[quest] add finalized: %d extra group(s), %d in all", count, 1 + count);
    g_add_quest = 0;
}

/* The registry calls this once, for the first QUEST_TARGETS_BUILDING subscriber. The call site
 * is EBOOT code, so the wrapper is queued for the JIT-cold title/menu window. */
extern "C" int mhfu_quest_install_targets(void)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .pre = targets_pre, .post = targets_post};
    mhfu_hook_rc_t status = mhfu_hook_install(MHFU_HOOK_BUILD_TARGETS, &target);
    mhfu_log("[quest] buildTargets wrapper %s (rc=%d)",
             status == MHFU_HOOK_OK ? "queued" : "FAILED", (int)status);
    return status;
}
