/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* brain.cpp's pure parts: checking a stick container, relocating its image and pointing a species
 * row's header words at it. Free of PSP headers, so the host test compiles them
 * (tests/brain_host.cpp). The layout is docs/formats/ai_script.md's Container section. */
#ifndef MHFU_CORE_BRAIN_LOGIC_H
#define MHFU_CORE_BRAIN_LOGIC_H

#include <stdint.h>
#include <string.h>

#include "mhfu/brain.h"
#include "addresses.gen.h"

#define BRAIN_MAGIC   0x4941484Du  /* 'MHAI' */
#define BRAIN_VERSION 1
#define BRAIN_HEAD    0x40
#define BRAIN_ROWS    MHFU_SPECIES_TABLE_COUNT   /* species rows */
#define BRAIN_WORDS   MHFU_SCRIPT_HEADERS_COUNT  /* header words in a row, one per map type */

/* Where a container is staged: the raw window in PPSSPP's 64 MB mode, else a user-partition block
 * (a real PSP, PPSSPP's 32 MB mode), which a quest exit leaves alone as it does volatile memory.
 * The installs keep at most BRAIN_STAGE_PART_MAX bytes of blocks, 256 KB: four times the largest
 * container (em1's, 63 KB), a ninth of what a real PSP has free in-game. */
enum { BRAIN_STAGE_RAW = 1, BRAIN_STAGE_PART };
#define BRAIN_STAGE_PART_MAX 0x40000u

typedef struct {
    int      route;    /* BRAIN_STAGE_* */
    uint32_t budget;   /* partition bytes a block may take now; 0 for the raw route */
} brain_stage_t;

/* The route for `raw` (xram's RAW mode) when the installs keep `taken` bytes of blocks already. */
static inline brain_stage_t brain_stage_plan(int raw, uint32_t taken)
{
    brain_stage_t plan = {BRAIN_STAGE_RAW, 0};
    if (raw) return plan;
    plan.route = BRAIN_STAGE_PART;
    plan.budget = taken < BRAIN_STAGE_PART_MAX ? BRAIN_STAGE_PART_MAX - taken : 0;
    return plan;
}

static inline const char *brain_stage_name(int route)
{
    return route == BRAIN_STAGE_RAW ? "raw" : "partition";
}

/* The container's header fields. */
enum {
    BRAIN_AT_VERSION = 0x04,
    BRAIN_AT_ROW     = 0x06,
    BRAIN_AT_ID      = 0x08,
    BRAIN_AT_LOAD    = 0x0C,
    BRAIN_AT_IMAGE   = 0x10,   /* offset, size */
    BRAIN_AT_RELOCS  = 0x18,   /* offset, count */
    BRAIN_AT_PATCHES = 0x20,   /* offset, count */
};
#define BRAIN_PATCH_BYTES 8  /* {u32 native header address, u32 image offset} */

static inline uint16_t brain_u16(const uint8_t *bytes)
{
    uint16_t value;
    memcpy(&value, bytes, 2);
    return value;
}

static inline uint32_t brain_u32(const uint8_t *bytes)
{
    uint32_t value;
    memcpy(&value, bytes, 4);
    return value;
}

static inline void brain_put(uint8_t *target, uint32_t value) { memcpy(target, &value, 4); }

/* Where a checked container's parts are: offsets from the file's first byte. */
typedef struct {
    uint32_t row, id;
    uint32_t image, size;       /* offset and bytes */
    uint32_t relocs, nrelocs;   /* offset and count */
    uint32_t patches, npatches;
} brain_view_t;

static inline int brain_inside(uint32_t file_size, uint32_t off, uint32_t count, uint32_t each)
{
    return (uint64_t)off + (uint64_t)count * each <= file_size;
}

/* 0 when file starts with a stick container's head for a row below `rows` (bytes_read, at least
 * BRAIN_HEAD of them), else a MHFU_BRAIN_E_*; view takes the head's fields. Where its sections lie
 * is for brain_check, which needs the whole file. */
static inline int brain_head(const uint8_t *file, uint32_t bytes_read, uint32_t rows,
                             brain_view_t *view)
{
    if (bytes_read < BRAIN_HEAD) return MHFU_BRAIN_E_SHORT;
    if (brain_u32(file) != BRAIN_MAGIC) return MHFU_BRAIN_E_MAGIC;
    if (brain_u16(file + BRAIN_AT_VERSION) != BRAIN_VERSION) return MHFU_BRAIN_E_VERSION;
    if (brain_u32(file + BRAIN_AT_LOAD) != 0) return MHFU_BRAIN_E_LOAD;
    view->row = brain_u16(file + BRAIN_AT_ROW);
    if (view->row >= rows) return MHFU_BRAIN_E_ROW;
    view->id = brain_u32(file + BRAIN_AT_ID);
    view->image = brain_u32(file + BRAIN_AT_IMAGE);
    view->size = brain_u32(file + BRAIN_AT_IMAGE + 4);
    view->relocs = brain_u32(file + BRAIN_AT_RELOCS);
    view->nrelocs = brain_u32(file + BRAIN_AT_RELOCS + 4);
    view->patches = brain_u32(file + BRAIN_AT_PATCHES);
    view->npatches = brain_u32(file + BRAIN_AT_PATCHES + 4);
    return 0;
}

/* Two heads of one script: the same row, image hash and size, and counts of relocs and patches.
 * A reinstall of it changes nothing, so it stages nothing. */
static inline int brain_same(const brain_view_t *left, const brain_view_t *right)
{
    return left->row == right->row && left->id == right->id && left->size == right->size
           && left->nrelocs == right->nrelocs && left->npatches == right->npatches;
}

/* 0 when file, bytes_read from a file, is a stick container for a row below `rows`, else a
 * MHFU_BRAIN_E_*. Everything the other functions read from file lies inside it, and inside the
 * image for a reloc word and a header: a 4-aligned word, a header with an address. */
static inline int brain_check(const uint8_t *file, uint32_t bytes_read, uint32_t rows,
                              brain_view_t *view)
{
    const int status = brain_head(file, bytes_read, rows, view);
    if (status) return status;
    if (view->image < BRAIN_HEAD || view->image % 4
        || !brain_inside(bytes_read, view->image, view->size, 1)
        || !brain_inside(bytes_read, view->relocs, view->nrelocs, 4)
        || !brain_inside(bytes_read, view->patches, view->npatches, BRAIN_PATCH_BYTES))
        return MHFU_BRAIN_E_SECTION;
    for (uint32_t reloc_index = 0; reloc_index < view->nrelocs; reloc_index++) {
        const uint32_t word_offset = brain_u32(file + view->relocs + 4 * reloc_index);
        if (word_offset % 4 || !brain_inside(view->size, word_offset, 1, 4))
            return MHFU_BRAIN_E_RELOC;
    }
    if (!view->npatches) return MHFU_BRAIN_E_PATCH;
    for (uint32_t patch_index = 0; patch_index < view->npatches; patch_index++) {
        const uint8_t *patch = file + view->patches + BRAIN_PATCH_BYTES * patch_index;
        const uint32_t image_offset = brain_u32(patch + 4);
        if (!brain_u32(patch) || image_offset % 4 || image_offset >= view->size)
            return MHFU_BRAIN_E_PATCH;
    }
    return 0;
}

/* The image's pointer words written for `load` (each had base 0), and `load` in the header; a
 * file read fresh, which brain_check passed. MHFU_BRAIN_E_LOAD for one placed already, so a
 * second pass cannot add `load` twice. */
static inline int brain_relocate(uint8_t *file, const brain_view_t *view, uint32_t load)
{
    if (brain_u32(file + BRAIN_AT_LOAD) != 0) return MHFU_BRAIN_E_LOAD;
    for (uint32_t reloc_index = 0; reloc_index < view->nrelocs; reloc_index++) {
        uint8_t *word = file + view->image + brain_u32(file + view->relocs + 4 * reloc_index);
        brain_put(word, brain_u32(word) + load);
    }
    brain_put(file + BRAIN_AT_LOAD, load);
    return 0;
}

/* The row's BRAIN_WORDS words, in `row` and at `address`: each lying wholly inside the chunk
 * [buffer, buffer + bytes) that holds a header's native address becomes load + its image offset
 * (each word on its own, so a row split over two chunks takes two calls). How many changed, their
 * map types as bits ORed into *mask unless it is 0. file is the relocated container at `load`. */
static inline int brain_patch_row(const uint8_t *file, const brain_view_t *view, uint32_t load,
                                  uint8_t *row, uint32_t address, uint32_t buffer, uint32_t bytes,
                                  uint32_t *mask)
{
    int changed_count = 0;
    for (uint32_t word_index = 0; word_index < BRAIN_WORDS; word_index++) {
        const uint64_t word = (uint64_t)address + 4 * word_index;
        if (word < buffer || word + 4 > (uint64_t)buffer + bytes) continue;
        const uint32_t native = brain_u32(row + 4 * word_index);
        for (uint32_t patch_index = 0; patch_index < view->npatches; patch_index++) {
            const uint8_t *patch = file + view->patches + BRAIN_PATCH_BYTES * patch_index;
            if (brain_u32(patch) != native) continue;
            brain_put(row + 4 * word_index, load + brain_u32(patch + 4));
            if (mask) *mask |= 1u << word_index;
            changed_count++;
            break;
        }
    }
    return changed_count;
}

/* brain_patch_row's inverse over the whole row, for the install that is replaced: a word that
 * holds load + a header's image offset goes back to that header's native address. How many. */
static inline int brain_unpatch_row(const uint8_t *file, const brain_view_t *view, uint32_t load,
                                    uint8_t *row)
{
    int changed_count = 0;
    for (uint32_t word_index = 0; word_index < BRAIN_WORDS; word_index++) {
        const uint32_t current = brain_u32(row + 4 * word_index);
        for (uint32_t patch_index = 0; patch_index < view->npatches; patch_index++) {
            const uint8_t *patch = file + view->patches + BRAIN_PATCH_BYTES * patch_index;
            if (load + brain_u32(patch + 4) != current) continue;
            brain_put(row + 4 * word_index, brain_u32(patch));
            changed_count++;
            break;
        }
    }
    return changed_count;
}

/* The row as the load of its species' model decides: the native words back when the game's own
 * model was loaded (the count, negative), else brain_patch_row. */
static inline int brain_follow_row(int refused, const uint8_t *file, const brain_view_t *view,
                                   uint32_t load, uint8_t *row, uint32_t address, uint32_t buffer,
                                   uint32_t bytes, uint32_t *mask)
{
    if (refused) return -brain_unpatch_row(file, view, load, row);
    return brain_patch_row(file, view, load, row, address, buffer, bytes, mask);
}

/* Bit word_index set when the row's word word_index lies in the image [load, load + size). */
static inline uint32_t brain_row_words(const uint8_t *row, uint32_t load, uint32_t size)
{
    uint32_t mask = 0;
    for (uint32_t word_index = 0; word_index < BRAIN_WORDS; word_index++) {
        const uint32_t word = brain_u32(row + 4 * word_index);
        if (word >= load && word - load < size) mask |= 1u << word_index;
    }
    return mask;
}

static inline const char *brain_error_text(int status)
{
    switch (status) {
    case MHFU_BRAIN_E_ARG:     return "no path";
    case MHFU_BRAIN_E_STAGE:   return "not staged (unreadable, or no room left to keep it)";
    case MHFU_BRAIN_E_SHORT:   return "shorter than a container's header";
    case MHFU_BRAIN_E_MAGIC:   return "not an MHAI container";
    case MHFU_BRAIN_E_VERSION: return "a container version this does not read";
    case MHFU_BRAIN_E_LOAD:    return "not a stick container (its load address is not 0)";
    case MHFU_BRAIN_E_ROW:     return "its row is no species row";
    case MHFU_BRAIN_E_SECTION: return "a section lies outside the file";
    case MHFU_BRAIN_E_RELOC:   return "a relocation lies outside the image";
    case MHFU_BRAIN_E_PATCH:   return "a header patch is missing, misplaced or has no address";
    case MHFU_BRAIN_E_FULL:    return "every row slot is in use";
    case MHFU_BRAIN_E_HOOK:    return "the chunk listener could not be registered";
    default:                   return "unknown error";
    }
}

#endif /* MHFU_CORE_BRAIN_LOGIC_H */
