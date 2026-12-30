/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * The heap arithmetic of a quest (inject.cpp): whether a model or stage file larger than the
 * game's still fits beside everything the engine loads in every area. Pure: game memory comes
 * through `word`, a file's current size through `bytes`, so a host test runs it.
 *
 * The engine asks both target groups' sizes before it allocates either, so one file is judged
 * against every other at once. Groups stay all quest; each area adds its stage PAC and at most
 * 4 - groups small-monster models.
 */
#ifndef MHFU_CORE_INJECT_PLAN_H
#define MHFU_CORE_INJECT_PLAN_H

#include <stdint.h>
#include "addresses.gen.h"

/* The u32 at an aligned game address. */
typedef uint32_t (*inject_word_fn)(uint32_t address);
/* The size engine file `file` has now: the game's, or a granted one, which sets *grown. */
typedef uint32_t (*inject_bytes_fn)(void *context, uint32_t file, int *grown);

enum {
    PLAN_QUEST_SLOT  = 13,      /* RESOURCE_TABLE row of the quest's own files */
    PLAN_QUEST_FILE  = 0x17CE,  /* what it holds in a quest */
    PLAN_STAGE_SLOT  = 0,       /* the area's stage PAC */
    PLAN_MODEL_SLOT  = 9,       /* rows 9..12: the monster models */
    PLAN_MODEL_SLOTS = 4,
    PLAN_FELYNE      = 0x0A,    /* added by the engine in hard-coded areas, or ... */
    PLAN_MELYNX      = 0x4A,    /* ... this instead */
    PLAN_CAMP        = 0x12,    /* added in each map's camp */
    PLAN_SPECIES     = 90,      /* SPECIES_TABLE rows */
    PLAN_VARIANTS    = 3,       /* area lists of a quest */
    PLAN_MEMBERS     = 5,       /* monsters of a target group at most */
};
/* Bytes of the largest stage PAC on the disc: the stage of an area the quest's lists lack. */
#define PLAN_LARGEST_STAGE 800768u
/* What a heap block costs past its bytes, rounded up to 16. */
#define PLAN_BLOCK_OVERHEAD 0x30u

static inline uint32_t plan_byte(inject_word_fn word, uint32_t address)
{
    return (word(address & ~3u) >> (8 * (address & 3u))) & 0xFF;
}

static inline uint32_t plan_half(inject_word_fn word, uint32_t address)
{
    return (word(address & ~3u) >> (8 * (address & 2u))) & 0xFFFF;
}

static inline uint32_t plan_slot(inject_word_fn word, int slot)
{
    return word(MHFU_RESOURCE_TABLE) + (uint32_t)slot * MHFU_RESOURCE_SLOT_SIZE;
}

/* 1 while a quest's files are loaded; the village has another file there, quest end none. */
static inline int inject_plan_open(inject_word_fn word)
{
    return word(MHFU_RESOURCE_TABLE)
           && plan_half(word, plan_slot(word, PLAN_QUEST_SLOT) + MHFU_RESOURCE_SLOT_FILE_ID)
                  == PLAN_QUEST_FILE;
}

/* The bytes the quest's files can share: the largest free block of the heap and the blocks the
 * stage and model slots hold now. */
static inline uint32_t inject_plan_base(inject_word_fn word)
{
    uint32_t held[1 + PLAN_MODEL_SLOTS];
    for (int index = 0; index <= PLAN_MODEL_SLOTS; index++) {
        const uint32_t slot =
            plan_slot(word, index ? PLAN_MODEL_SLOT + index - 1 : PLAN_STAGE_SLOT);
        const int used = plan_half(word, slot + MHFU_RESOURCE_SLOT_FILE_ID) != 0xFFFF;
        held[index] = used ? word(slot + MHFU_RESOURCE_SLOT_DATA) : 0;
    }
    uint32_t largest = 0, own = 0;
    uint32_t node = word(word(MHFU_RESOURCE_MANAGER_PTR) + MHFU_RESOURCE_MANAGER_NODES);
    for (int count = 0; node && count < 4096; count++) {
        const uint32_t free_bytes = word(node + MHFU_HEAP_NODE_FREE) * 16;
        if (free_bytes > largest) largest = free_bytes;
        for (int index = 0; index <= PLAN_MODEL_SLOTS; index++)
            if (held[index] == node + MHFU_HEAP_NODE_SIZE) {
                own += word(node + MHFU_HEAP_NODE_USED) * 16;
                break;
            }
        node = word(node + MHFU_HEAP_NODE_NEXT);
    }
    return largest + own;
}

typedef struct {
    uint32_t groups;    /* bytes of the target groups' blocks */
    uint32_t area;      /* bytes of the most an area adds */
    int      counted;   /* the candidate is part of the sum, so the sum bounds it */
} inject_need_t;

typedef struct {
    inject_word_fn  word;
    inject_bytes_fn bytes;
    void           *context;
    uint32_t        candidate, candidate_bytes;
    int             counted;
} plan_ask_t;

/* The block of engine file `file`: the candidate's size for the candidate. *grown, when asked,
 * says it is larger than the game's. */
static inline uint32_t plan_block(plan_ask_t *ask, uint32_t file, int *grown)
{
    uint32_t size;
    int larger = 0;
    if (file == ask->candidate) { ask->counted = 1; larger = 1; size = ask->candidate_bytes; }
    else size = ask->bytes(ask->context, file, &larger);
    if (grown) *grown = larger;
    return ((size + 15u) & ~15u) + PLAN_BLOCK_OVERHEAD;
}

static inline uint32_t plan_monster(plan_ask_t *ask, uint32_t species)
{
    return plan_block(ask, MHFU_MONSTER_PAC + MHFU_ENGINE_SKEW + species, 0);
}

/* What a target group holds at most. A swap frees the member before and takes a block of the next
 * one's size: a grown member past the second also counts the largest of those between, or the
 * stage could fill the hole (so some quests of three monsters are refused). */
static inline uint32_t plan_group(plan_ask_t *ask, uint32_t target, int members)
{
    uint32_t largest = 0, between = 0, hole = 0;
    for (int member = 0; member < members && member < PLAN_MEMBERS; member++) {
        const uint32_t id =
            plan_byte(ask->word, target + MHFU_QUEST_TARGET_EM_ID + (uint32_t)member);
        if (id >= PLAN_SPECIES) continue;
        int grown = 0;
        const uint32_t size =
            plan_block(ask, MHFU_MONSTER_PAC + MHFU_ENGINE_SKEW + id, &grown);
        if (size > largest) largest = size;
        if (member > 1 && grown) hole = between;
        if (member && size > between) between = size;
    }
    return largest + hole;
}

/* The blocks of an area's small monsters: those of `row` (4 species, or 0) and the engine's own,
 * each species once, the `slots` largest. */
static inline uint32_t plan_small(plan_ask_t *ask, uint32_t row, int slots)
{
    uint32_t species[6], sizes[6];
    int count = 0;
    uint32_t felyne = plan_monster(ask, PLAN_FELYNE);
    const uint32_t melynx = plan_monster(ask, PLAN_MELYNX);
    species[count] = PLAN_FELYNE; sizes[count++] = melynx > felyne ? melynx : felyne;
    species[count] = PLAN_CAMP;   sizes[count++] = plan_monster(ask, PLAN_CAMP);
    for (int index = 0; row && index < 4; index++) {
        const uint32_t id = ask->word(row + 4u * (uint32_t)index);
        int known = id >= PLAN_SPECIES;
        for (int other = 0; other < count; other++) known |= species[other] == id;
        if (known) continue;
        species[count] = id;
        sizes[count++] = plan_monster(ask, id);
    }
    uint32_t total = 0;
    for (int taken = 0; taken < slots && taken < count; taken++) {
        int best = 0;
        for (int index = 1; index < count; index++)
            if (sizes[index] > sizes[best]) best = index;
        total += sizes[best];
        sizes[best] = 0;
    }
    return total;
}

/* What the quest at `quest` needs when `candidate` weighs `candidate_bytes`. */
static inline inject_need_t inject_plan_need(inject_word_fn word, inject_bytes_fn bytes,
                                             void *context, uint32_t quest, uint32_t candidate,
                                             uint32_t candidate_bytes)
{
    plan_ask_t ask = {word, bytes, context, candidate, candidate_bytes, 0};
    inject_need_t need = {0, 0, 0};

    int groups = 0;
    uint32_t first_species = PLAN_SPECIES;
    for (int group = 0; group < (int)MHFU_QUEST_TARGETS_COUNT; group++) {
        const uint32_t target =
            quest + MHFU_QUEST_TARGETS + (uint32_t)group * MHFU_QUEST_TARGET_SIZE;
        const int members = (int8_t)plan_byte(word, target + MHFU_QUEST_TARGET_COUNT);
        if (members <= 0) continue;
        const uint32_t leader = plan_byte(word, target + MHFU_QUEST_TARGET_EM_ID);
        if (leader == first_species) continue;   /* the engine loads one block for both */
        if (!group) first_species = leader;
        need.groups += plan_group(&ask, target, members);
        groups++;
    }
    const int slots = PLAN_MODEL_SLOTS - groups;

    need.area = (((PLAN_LARGEST_STAGE + 15u) & ~15u) + PLAN_BLOCK_OVERHEAD)
                + plan_small(&ask, 0, slots);
    const uint32_t records = word(quest + MHFU_QUEST_RECORDS);
    const uint32_t tables = word(quest + MHFU_QUEST_AREA_TABLES);
    for (int variant = 0; tables && variant < PLAN_VARIANTS; variant++) {
        const uint32_t offset = word(tables + 4u * (uint32_t)variant);
        if (!offset) break;
        for (int index = 0; index < 64; index++) {
            const uint32_t row = records + offset + (uint32_t)index * MHFU_QUEST_AREA_ROW_SIZE;
            const uint32_t area = word(row + MHFU_QUEST_AREA_ROW_AREA);
            if (!area) break;
            if (area > MHFU_MONSTER_PAC - MHFU_STAGE_PAC) continue;
            const uint32_t monsters = word(row + MHFU_QUEST_AREA_ROW_MONSTERS);
            const uint32_t list = monsters + 1 >= 2 ? records + monsters : 0;
            const uint32_t total =
                plan_block(&ask, MHFU_STAGE_PAC + MHFU_ENGINE_SKEW + area, 0)
                + plan_small(&ask, list, slots);
            if (total > need.area) need.area = total;
        }
    }
    need.counted = ask.counted;
    return need;
}

#endif /* MHFU_CORE_INJECT_PLAN_H */
