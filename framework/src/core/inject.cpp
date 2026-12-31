/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * A file on the memory stick stands in for one of the game's (mhfu/inject.h). Two slots of the
 * file system's vtable are swapped: the size the game asks for before it takes a heap block, and
 * the load into that block. A file larger than the game's is granted only where the whole quest
 * still fits (inject_plan.h).
 *
 * A registration's path holds for a whole plan: a changed one waits for the next.
 *
 * Only a load the DataManager queues into one of its slots is replaced: it marks the slot ready
 * once the file system says it is not loading, which a load that never queued satisfies. Every
 * other load, and every failure, goes to the game's function with its own arguments.
 */
#include <stdio.h>             /* snprintf */
#include <string.h>

#include "mhfu/events.h"
#include "mhfu/hooks.h"
#include "mhfu/inject.h"
#include "mhfu/log.h"
#include "internal.h"
#include "inject_plan.h"
#include "addresses.gen.h"
#include "hooks.gen.h"

typedef uint32_t (*size_fn)(uint32_t self, uint32_t file);
typedef uint32_t (*load_fn)(uint32_t self, uint32_t file, uint32_t buffer, uint32_t size,
                            uint32_t notify, uint32_t cancelled, uint32_t flag);

#ifndef MHFU_HOST
#include <pspiofilemgr.h>
#include <pspthreadman.h>
#include <psputils.h>          /* sceKernelDcache* */
#define GAME_FILE_SIZE ((size_fn)MHFU_FILE_SIZE)
#define GAME_LOAD_ASYNC ((load_fn)MHFU_FILE_LOAD_ASYNC)
static uint32_t word_at(uint32_t address) { return *(volatile uint32_t *)address; }
static uint8_t *bytes_at(uint32_t address) { return (uint8_t *)address; }
#else
#include "inject_host.h"       /* the tests' file calls */
#define GAME_FILE_SIZE mhfu_host_file_size
#define GAME_LOAD_ASYNC mhfu_host_load_async
static uint32_t word_at(uint32_t address) { return *mhfu_host_word(address); }
static uint8_t *bytes_at(uint32_t address) { return (uint8_t *)mhfu_host_word(address); }
#endif

#define OWNER "mhfu_inject"
#define ENTRIES 8
#define PIECE 0x10000u
#define SMALLEST 0x40u

enum { LOAD_NONE = 0, LOAD_OURS, LOAD_GAMES };

typedef struct {
    uint32_t file;             /* engine file id, 0 = free */
    uint32_t stand_in;         /* the game file that is this one's "game's own", 0: itself */
    uint32_t plan;             /* the plan the answer is of */
    uint32_t answer;           /* the size asked for in that plan */
    uint8_t  loaded;           /* logged once with the thread's state */
    uint8_t  outcome;          /* of the last load, LOAD_* */
    char     path[160];        /* the game thread's */
    char     pending[160];     /* a changed path, taken at the next plan */
    volatile uint8_t changed;  /* pending is whole */
} entry_t;

static entry_t  g_entries[ENTRIES];
static uint32_t g_plan;        /* 0 = none yet; a new one at every quest's targets */
static uint32_t g_base;        /* the plan's heap bytes, 0 = not measured */
static uint32_t g_fallback;    /* the file whose game load is being queued: its size is the game's */
static uint8_t  g_hooked;      /* both slots are ours */
static uint8_t  g_foreign;     /* a foreign caller is logged once */
static void   (*g_listener)(uint32_t file);

static entry_t *find(uint32_t file)
{
    for (int index = 0; index < ENTRIES; index++)
        if (file && g_entries[index].file == file) return &g_entries[index];
    return 0;
}

static void settle(entry_t *entry, uint8_t outcome)
{
    entry->outcome = outcome;
    mhfu_own_species_loaded(entry->file);
    if (g_listener) g_listener(entry->file);
}

/* The bytes of path, 0 when it is missing. */
static uint32_t path_size(const char *path)
{
    SceIoStat stat;
    memset(&stat, 0, sizeof(stat));
    return sceIoGetstat(path, &stat) < 0 ? 0 : (uint32_t)stat.st_size;
}

/* The game's file for `file` of `entry`. */
static uint32_t own_file(const entry_t *entry, uint32_t file)
{
    return entry && entry->stand_in ? entry->stand_in : file;
}

/* What the plan sums for a file: a granted entry's size, else the game's. */
static uint32_t planned_bytes(void *context, uint32_t file, int *grown)
{
    const entry_t *entry = find(file);
    const uint32_t game = GAME_FILE_SIZE((uint32_t)(uintptr_t)context, own_file(entry, file));
    if (!entry || entry->plan != g_plan) return game;
    *grown = entry->answer > game;
    return entry->answer;
}

/* The size this plan gives entry: its file's where that is larger and the quest still fits it,
 * else the game's; never less, the game's own file must fit where ours is refused. */
static uint32_t decide(const entry_t *entry, uint32_t self, uint32_t game)
{
    const uint32_t ours = path_size(entry->path);
    if (ours < SMALLEST || ours <= game) return game;
    if (!g_base) g_base = inject_plan_base(word_at);
    const inject_need_t need = inject_plan_need(word_at, planned_bytes, (void *)(uintptr_t)self,
                                                word_at(MHFU_QUEST_PTR), entry->file, ours);
    const int granted = need.counted && need.groups + need.area <= g_base;
    mhfu_log("[inject] plan file %u: ours %u, game %u, base %u, groups %u, area %u: %s",
             (unsigned)entry->file, (unsigned)ours, (unsigned)game, (unsigned)g_base,
             (unsigned)need.groups, (unsigned)need.area,
             granted ? "granted" : need.counted ? "refused" : "refused, not a file of this quest");
    return granted ? ours : game;
}

/* FILE_SYSTEM.SIZE. The answer is fixed at the first ask of a plan: the game copies that many
 * bytes out of its prefetch cache later. */
static uint32_t file_size(uint32_t self, uint32_t file)
{
    file &= 0xFFFF;
    entry_t *entry = find(file);
    const uint32_t game = GAME_FILE_SIZE(self, own_file(entry, file));
    if (!entry || file == g_fallback || !g_plan || !inject_plan_open(word_at)) return game;
    if (entry->plan != g_plan) {
        const uint32_t answer = decide(entry, self, game);
        entry->answer = answer;
        entry->plan = g_plan;
    }
    return entry->answer > game ? entry->answer : game;
}

/* The DataManager slot whose load this is, -1 for another caller's. */
static int slot_of(uint32_t cancelled, uint32_t buffer)
{
    const uint32_t table = word_at(MHFU_RESOURCE_TABLE);
    for (int slot = 0; table && slot < (int)MHFU_RESOURCE_SLOTS; slot++) {
        const uint32_t row = table + (uint32_t)slot * MHFU_RESOURCE_SLOT_SIZE;
        if (cancelled == row + MHFU_RESOURCE_SLOT_CANCELLED)
            return word_at(row + MHFU_RESOURCE_SLOT_DATA) == buffer ? slot : -1;
    }
    return -1;
}

/* The bytes the heap block at buffer was asked for, 0 when the index has no row for it. */
static uint32_t block_bytes(uint32_t buffer)
{
    const uint32_t blocks = word_at(MHFU_RESOURCE_MANAGER_PTR) + MHFU_RESOURCE_MANAGER_BLOCKS;
    for (int index = 0; index < (int)MHFU_RESOURCE_MANAGER_BLOCKS_COUNT; index++) {
        const uint32_t row = blocks + (uint32_t)index * MHFU_RESOURCE_BLOCK_SIZE;
        if (word_at(row + MHFU_RESOURCE_BLOCK_ADDRESS) == buffer
            && word_at(row + MHFU_RESOURCE_BLOCK_TAG) != 0xFFFFFFFFu)
            return word_at(row + MHFU_RESOURCE_BLOCK_BYTES);
    }
    return 0;
}

/* length bytes of file into buffer: first up to a 64-byte boundary (a heap block is only 16-byte
 * aligned), then pieces. 0 on a short read. */
static int read_pieces(SceUID file, uint32_t buffer, uint32_t length)
{
    uint32_t piece = (64u - (buffer & 63u)) & 63u;
    if (!piece) piece = PIECE;
    while (length) {
        const uint32_t bytes = piece < length ? piece : length;
        if (sceIoRead(file, bytes_at(buffer), bytes) != (int)bytes) return 0;
        buffer += bytes;
        length -= bytes;
        piece = PIECE;
    }
    return 1;
}

/* The path's file into buffer of room bytes: its length, or 0 with why not in *why and its
 * length in *length. */
static uint32_t read_into(const char *path, uint32_t buffer, uint32_t room, uint32_t *length,
                          const char **why)
{
    *length = 0;
    const SceUID file = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (file < 0) { *why = "no file"; return 0; }
    *length = (uint32_t)sceIoLseek(file, 0, PSP_SEEK_END);
    sceIoLseek(file, 0, PSP_SEEK_SET);
    *why = *length < SMALLEST ? "too short" : *length > room ? "longer than the room" : 0;
    if (!*why) {
        sceKernelDcacheWritebackInvalidateRange(bytes_at(buffer), room);
        if (!read_pieces(file, buffer, *length)) {
            *why = "short read";
            /* what was read goes out of the cache before the game loads into the block */
            sceKernelDcacheWritebackInvalidateRange(bytes_at(buffer), room);
        }
    }
    sceIoClose(file);
    return *why ? 0 : *length;
}

static void log_loaded(entry_t *entry, uint32_t length, uint32_t buffer)
{
    char state[64] = "";
#ifndef MHFU_HOST
    if (!entry->loaded) {
        SceKernelThreadInfo info;
        memset(&info, 0, sizeof(info));
        info.size = sizeof(info);
        sceKernelReferThreadStatus(0, &info);
        snprintf(state, sizeof(state), " (thread %s, %d stack free)", info.name,
                 sceKernelCheckThreadStack());
    }
#endif
    entry->loaded = 1;
    mhfu_log("[inject] file %u: %u bytes from %s at 0x%08X%s", (unsigned)entry->file,
             (unsigned)length, entry->path, (unsigned)buffer, state);
}

/* FILE_SYSTEM.LOAD_ASYNC. A replaced file is read here and nothing is queued. */
static uint32_t load_async(uint32_t self, uint32_t file, uint32_t buffer, uint32_t size,
                           uint32_t notify, uint32_t cancelled, uint32_t flag)
{
    entry_t *entry = find(file & 0xFFFF);
    if (entry && buffer) {
        const int slot = slot_of(cancelled, buffer);
        if (slot >= 0) {
            const uint32_t game = GAME_FILE_SIZE(self, own_file(entry, file & 0xFFFF));
            /* the prefetch slots' cache is the file system's own room: what it was told */
            uint32_t room = slot >= (int)MHFU_PREFETCH_SLOT_FIRST && slot <= (int)MHFU_PREFETCH_SLOT_LAST
                                ? file_size(self, file)
                                                         : block_bytes(buffer);
            if (!room) room = game;
            uint32_t length;
            const char *why;
            if (read_into(entry->path, buffer, room, &length, &why)) {
                const uint32_t end = room < game ? room : game;
                if (end > length) memset(bytes_at(buffer + length), 0, end - length);
                sceKernelDcacheWritebackRange(bytes_at(buffer), room);
                log_loaded(entry, length, buffer);
                settle(entry, LOAD_OURS);
                return 1;   /* as the game's own: the load was taken */
            }
            mhfu_log("[inject] file %u FAILED: %s, ours %u, room %u: the game's own file is loaded",
                     (unsigned)entry->file, why, (unsigned)length, (unsigned)room);
            settle(entry, LOAD_GAMES);
        } else {
            if (!g_foreign)
                mhfu_log("[inject] file %u is loaded by no DataManager slot: left to the game",
                         (unsigned)entry->file);
            g_foreign = 1;
        }
        g_fallback = entry->file;   /* a size of -1 is asked for again while it is queued */
    }
    const uint32_t result =
        GAME_LOAD_ASYNC(self, own_file(entry, file), buffer, size, notify, cancelled, flag);
    g_fallback = 0;
    return result;
}

static void targets_building(const mhfu_quest_ctx_t * /*ctx*/)
{
    if (!++g_plan) g_plan = 1;
    g_base = 0;
    for (int index = 0; index < ENTRIES; index++) {
        entry_t *entry = &g_entries[index];
        if (!entry->changed) continue;
        entry->changed = 0;
        memcpy(entry->path, entry->pending, sizeof(entry->path));
        entry->outcome = LOAD_NONE;
        entry->loaded = 0;
    }
}

/* Both slots or neither. */
static int install(void)
{
    if (g_hooked) return 0;
    const mhfu_hook_target_t size_target = {
        .owner = OWNER, .call = (uint32_t)(uintptr_t)&file_size};
    const mhfu_hook_target_t load_target = {
        .owner = OWNER, .call = (uint32_t)(uintptr_t)&load_async};
    const mhfu_hook_rc_t sized = mhfu_hook_install(MHFU_HOOK_FILE_SIZE, &size_target);
    const mhfu_hook_rc_t loaded = sized == MHFU_HOOK_OK
        ? mhfu_hook_install(MHFU_HOOK_FILE_LOAD_ASYNC, &load_target) : sized;
    mhfu_hook_rc_t planned = loaded;
    if (loaded == MHFU_HOOK_OK)
        planned = mhfu_on_quest_targets_building(targets_building, 0, OWNER);
    mhfu_log("[inject] file system hooks rc=%d/%d/%d", (int)sized, (int)loaded, (int)planned);
    if (planned != MHFU_HOOK_OK) {
        mhfu_hook_release(OWNER);
        return -3;
    }
    g_hooked = 1;
    return 0;
}

int mhfu_inject_register(uint32_t file_id, const char *path)
{
    if (!path || !path[0] || !file_id || file_id > 0xFFFF
        || strlen(path) >= sizeof(g_entries[0].path))
        return -1;
    entry_t *entry = find(file_id);
    for (int index = 0; index < ENTRIES && !entry; index++)
        if (!g_entries[index].file) entry = &g_entries[index];
    if (!entry) {
        mhfu_log("[inject] table full, file %u refused", (unsigned)file_id);
        return -2;
    }
    const int status = install();
    if (status) return status;
    entry->changed = 0;                 /* off while pending is written */
    if (entry->file != file_id) {
        memcpy(entry->path, path, strlen(path) + 1);
        entry->file = file_id;          /* last: the game thread finds it whole */
    } else if (strcmp(entry->path, path)) {
        memcpy(entry->pending, path, strlen(path) + 1);
        entry->changed = 1;
    }
    mhfu_log("[inject] registered file %u %s", (unsigned)file_id, path);
    return 0;
}

void mhfu_inject_stand_in(uint32_t file_id, uint32_t game_file)
{
    entry_t *entry = find(file_id);
    if (entry) entry->stand_in = game_file;
}

int mhfu_inject_served(uint32_t file_id, const char *path)
{
    const entry_t *entry = find(file_id);
    return entry && entry->outcome == LOAD_OURS && !strcmp(entry->path, path);
}

int mhfu_inject_refused(uint32_t file_id)
{
    const entry_t *entry = find(file_id);
    return entry && entry->outcome == LOAD_GAMES;
}

void mhfu_inject_on_load(void (*listener)(uint32_t file_id)) { g_listener = listener; }
