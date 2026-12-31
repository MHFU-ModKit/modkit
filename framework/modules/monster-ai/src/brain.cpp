/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* AI scripts from the memory stick (mhfu/brain.h).
 *
 *   install   stages the container (raw extra RAM, else a partition block), checks and relocates
 *             it, and points the target row's header words at the image if the overlay holds them
 *             now; the target is the container's row, or one that holds its native words
 *   chunk     every DATA.BIN chunk decrypt: the words of the row it holds go to the image
 *   model     a row whose species' served model was refused stays native (mhfu/inject.h)
 *
 * The listener runs on the game thread and install on the Lua thread, so a reinstall fills the
 * record the listener is not using and then flips g_live; the listener never reads a record that
 * is being written. Data writes only: a monster already running keeps the script it has. */
#include "mhfu/brain.h"
#include "mhfu/inject.h"
#include "mhfu/log.h"
#include "addresses.gen.h"
#include "internal.h"
#include "brain_logic.h"
#include "xram.h"

#ifndef MHFU_HOST
static uint8_t *bytes_at(uint32_t address) { return (uint8_t *)(uintptr_t)address; }
#else
#include "brain_wired.h"       /* the test's memory */
#endif

typedef struct {
    uint32_t     file;     /* the staged container, its image relocated */
    uint32_t     load;     /* the image's address */
    uint32_t     target;   /* the row patched, whose model file is asked about */
    brain_view_t view;
    uint32_t     patched;  /* row words pointed at the image: the listener's count */
} brain_rec_t;

static brain_rec_t g_records[MHFU_BRAIN_MAX][2];   /* by slot; g_live says which is live */
static volatile uint32_t g_live[MHFU_BRAIN_MAX];
static volatile uint32_t g_count;              /* slots in use, filled in order */
static uint32_t g_taken;                       /* partition bytes the installs keep, never freed */

static brain_rec_t *live(uint32_t slot) { return &g_records[slot][g_live[slot]]; }

/* row's slot; g_count when it has none yet, which is MHFU_BRAIN_MAX once every slot is taken. */
static uint32_t slot_of(uint32_t row)
{
    uint32_t slot = 0;
    while (slot < g_count && live(slot)->target != row) slot++;
    return slot;
}

static uint32_t row_addr(uint32_t row) { return MHFU_SCRIPT_HEADERS + row * MHFU_SPECIES_STRIDE; }

static uint32_t model_file(uint32_t row) { return MHFU_MONSTER_PAC + MHFU_ENGINE_SKEW + row; }

/* The words of record's row inside [chunk_addr, chunk_addr + bytes) to the image, or all of them
 * back to native while the game's own model is in; logged when any moved. */
static void apply(brain_rec_t *record, uint32_t chunk_addr, uint32_t bytes)
{
    const uint32_t row_address = row_addr(record->target);
    uint32_t mask = 0;
    const int patch_count = brain_follow_row(
        mhfu_inject_refused(model_file(record->target)), bytes_at(record->file),
        &record->view, record->load, bytes_at(row_address), row_address, chunk_addr,
        bytes, &mask);
    if (patch_count < 0)
        mhfu_log("[brain] row %u: %d word(s) native, the game's own model is in",
                 (unsigned)record->target, -patch_count);
    if (patch_count <= 0) return;
    record->patched += (uint32_t)patch_count;
    mhfu_log("[brain] row %u: %d word(s) to image 0x%08X, map types 0x%05X, in 0x%08X+0x%X",
             (unsigned)record->target, patch_count, (unsigned)record->load, (unsigned)mask, (unsigned)chunk_addr,
             (unsigned)bytes);
}

static void on_chunk(uint32_t chunk_addr, uint32_t bytes)
{
    const uint32_t slot_count = g_count;
    for (uint32_t slot = 0; slot < slot_count; slot++) apply(live(slot), chunk_addr, bytes);
}

static void on_load(uint32_t file)
{
    const uint32_t slot_count = g_count;
    for (uint32_t slot = 0; slot < slot_count; slot++)
        if (model_file(live(slot)->target) == file)
            apply(live(slot), row_addr(live(slot)->target), 4 * BRAIN_WORDS);
}

/* The container into its route's memory, at install, not at the first quest-load patch: the read
 * needs ms0, which a load closes, and a few KB beside the resident Lua slab is no new footprint.
 * Its address and *size, 0 when not staged; *route says where. */
static uint32_t stage(const char *path, uint32_t *size, int *route)
{
    if (!mhfu_xram_mode) mhfu_xram_init();
    const brain_stage_t plan = brain_stage_plan(mhfu_xram_mode == XRAM_RAW, g_taken);
    *route = plan.route;
    if (plan.route == BRAIN_STAGE_RAW) return mhfu_xram_stage_file(path, size);
    uint32_t taken = 0;
    const uint32_t address = mhfu_xram_stage_part(path, plan.budget, size, &taken);
    g_taken += address ? taken : 0;
    return address;
}

static int fail(const char *path, int status)
{
    mhfu_log("[brain] %s: %s", path, brain_error_text(status));
    return status;
}

/* target below 0: the row the container names. */
static int install(const char *path, int target)
{
    static int s_listening;
    if (!path || !*path) return MHFU_BRAIN_E_ARG;
    /* the head first: the live script again stages nothing, and a full table takes no block */
    uint8_t head[BRAIN_HEAD];
    if (mhfu_xram_peek(path, head, sizeof(head)) != sizeof(head))
        return fail(path, MHFU_BRAIN_E_STAGE);
    brain_view_t view;
    int status = brain_head(head, sizeof(head), BRAIN_ROWS, &view);
    if (status) return fail(path, status);
    uint32_t row = target < 0 ? view.row : (uint32_t)target;
    uint32_t slot = slot_of(row);
    if (slot < g_count && brain_same(&live(slot)->view, &view)) {
        mhfu_log("[brain] row %u id %08X unchanged", (unsigned)row, (unsigned)view.id);
        return (int)row;
    }
    if (slot == MHFU_BRAIN_MAX) return fail(path, MHFU_BRAIN_E_FULL);

    uint32_t size = 0;
    int route = 0;
    const uint32_t file = stage(path, &size, &route);   /* a failed install keeps it */
    if (!file) return fail(path, MHFU_BRAIN_E_STAGE);
    status = brain_check(bytes_at(file), size, BRAIN_ROWS, &view);
    if (status) return fail(path, status);

    if (target < 0) row = view.row;   /* the file may have changed since the head was read */
    slot = slot_of(row);
    if (slot == MHFU_BRAIN_MAX) return fail(path, MHFU_BRAIN_E_FULL);
    const uint32_t load = file + view.image;
    status = brain_relocate(bytes_at(file), &view, load);
    if (status) return fail(path, status);
    if (!s_listening) {
        if (mhfu_ai_on_chunk(on_chunk) != 0) return fail(path, MHFU_BRAIN_E_HOOK);
        mhfu_inject_on_load(on_load);
        s_listening = 1;
    }

    const int fresh = slot == g_count;
    brain_rec_t old = {};
    if (!fresh) old = *live(slot);
    const uint32_t next = fresh ? 0 : 1 - g_live[slot];
    brain_rec_t *record = &g_records[slot][next];
    record->file = file;
    record->load = load;
    record->view = view;
    record->target = row;
    record->patched = 0;
    __asm__ __volatile__("" ::: "memory");   /* the record, then the flip */
    g_live[slot] = next;
    __asm__ __volatile__("" ::: "memory");
    if (fresh) g_count = slot + 1;

    /* the row now: back to native what the replaced install pointed at, then to this image */
    if (!fresh)
        brain_unpatch_row(bytes_at(old.file), &old.view, old.load,
                          bytes_at(row_addr(row)));
    mhfu_log("[brain] row %u id %08X image 0x%08X %u bytes, staged %s, partition kept %u of %u",
             (unsigned)row, (unsigned)view.id, (unsigned)load, (unsigned)view.size,
             brain_stage_name(route), (unsigned)g_taken, (unsigned)BRAIN_STAGE_PART_MAX);
    apply(record, row_addr(row), 4 * BRAIN_WORDS);
    return (int)row;
}

extern "C" int mhfu_brain_install(const char *path) { return install(path, -1); }

extern "C" int mhfu_brain_install_row(const char *path, int row)
{
    if (row <= 0 || row >= (int)BRAIN_ROWS) return fail(path ? path : "", MHFU_BRAIN_E_ROW);
    return install(path, row);
}

extern "C" const char *mhfu_brain_error(int status) { return brain_error_text(status); }

extern "C" int mhfu_brain_status(int row, mhfu_brain_status_t *out)
{
    if (!out || row < 0) return 0;
    const uint32_t slot_count = g_count;
    for (uint32_t slot = 0; slot < slot_count; slot++) {
        const brain_rec_t *record = live(slot);
        if (record->target != (uint32_t)row) continue;
        out->id = record->view.id;
        out->image = record->load;
        out->size = record->view.size;
        out->headers = record->view.npatches;
        out->patched = record->patched;
        out->words = brain_row_words(bytes_at(row_addr((uint32_t)row)), record->load,
                                     record->view.size);
        return 1;
    }
    return 0;
}
