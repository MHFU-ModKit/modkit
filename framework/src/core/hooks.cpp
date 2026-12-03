/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Hook arbitration (hooks.h): every patched word or vtable slot has one owner and keeps its
 * original value for the release, and the row of hooks.toml it belongs to says how and when it
 * is written and builds its stub. Code patches that wait for a JIT-cold screen queue here and the
 * deferred thread lands them; a wrapper in the code cave is built once per shape. */
#include <string.h>

#include "mhfu/hooks.h"
#include "mhfu/mips.h"
#include "mhfu/log.h"
#include "internal.h"
#include "addresses.gen.h"
#include "hooks.gen.h"

#ifndef MHFU_HOST
#include <pspsdk.h>
#include <psputils.h>
#include <pspthreadman.h>
#define WORD(a) (*(volatile uint32_t *)(uintptr_t)(a))
#else
#define WORD(a) (*mhfu_host_word(a))
#endif

#define MAX_HOOKS    64
#define MAX_QUEUED   32
#define MAX_WRAPPERS 48
#define OWNER_LEN    32

enum hook_kind { HK_FREE = 0, HK_CODE, HK_VTABLE };

typedef struct {
    uint8_t  kind;
    uint8_t  word_count;   /* words: 1, or 2 for a detour */
    uint32_t addr;
    uint32_t original[2];
    char     owner[OWNER_LEN];
} hook_record_t;

typedef struct {
    uint8_t  pending;
    uint8_t  word_count;
    uint8_t  warned;           /* expect mismatch logged */
    uint32_t addr;
    uint32_t expect[2];
    uint32_t word[2];
    char     owner[OWNER_LEN];
} queued_t;

typedef struct {
    mhfu_wrap_t wrap;
    uint32_t    wrapper;       /* 0: free */
} wrapper_rec_t;

static hook_record_t g_hooks[MAX_HOOKS];
static queued_t      g_queue[MAX_QUEUED];
static wrapper_rec_t g_wrappers[MAX_WRAPPERS];
static uint32_t      g_mismatch_logged[MAX_WRAPPERS];   /* first_mismatch: addrs logged once */
static const char   *g_holder;                          /* who a CONFLICT met, under the lock */

/* --- platform: the lock and the cache-coherent code write ------------------------------ */

#ifndef MHFU_HOST
static SceUID g_lock = -1;
static void lock(void)   { if (g_lock >= 0) sceKernelWaitSema(g_lock, 1, 0); }
static void unlock(void) { if (g_lock >= 0) sceKernelSignalSema(g_lock, 1); }

/* Ranged invalidate per write: the one path that makes PPSSPP drop a stale JIT block, and the
 * order real hardware needs (dcache writeback, then icache). */
extern "C" void mhfu_smc_patch_word(uint32_t addr, uint32_t word)
{
    WORD(addr) = word;
    sceKernelDcacheWritebackInvalidateRange((const void *)(uintptr_t)addr, 4);
    sceKernelIcacheInvalidateRange((const void *)(uintptr_t)addr, 4);
}

extern "C" void mhfu_hook_flush_caches(void)
{
    sceKernelDcacheWritebackInvalidateAll();
    sceKernelIcacheInvalidateAll();
}

static void data_write(uint32_t addr, uint32_t word)
{
    WORD(addr) = word;   /* a data write: the JIT cannot miss it */
    sceKernelDcacheWritebackInvalidateRange((const void *)(uintptr_t)addr, 4);
}
#else
static void lock(void)   {}
static void unlock(void) {}
extern "C" void mhfu_smc_patch_word(uint32_t addr, uint32_t word) { WORD(addr) = word; }
extern "C" void mhfu_hook_flush_caches(void) {}
static void data_write(uint32_t addr, uint32_t word) { WORD(addr) = word; }
#endif

extern "C" void mhfu_hook_init(void)
{
    memset(g_hooks, 0, sizeof(g_hooks));
    memset(g_queue, 0, sizeof(g_queue));
    memset(g_wrappers, 0, sizeof(g_wrappers));
    memset(g_mismatch_logged, 0, sizeof(g_mismatch_logged));
#ifndef MHFU_HOST
    if (g_lock < 0) g_lock = sceKernelCreateSema("mhfu_hooks", 0, 1, 1, 0);
#endif
}

/* --- the rows (hooks.toml, rendered by tools/hooks.py) ---------------------------------- */

enum { ROW_VTABLE, ROW_WORD, ROW_CALL, ROW_DETOUR };
enum { WHEN_NOW, WHEN_QUIET, WHEN_OVERLAY_LOAD };
/* the helpers a target hands over (tools/hooks.py Hook.helpers) */
enum { ROW_PRE = 1, ROW_POST = 2, ROW_BASE = 4, ROW_FUNC = 8, ROW_AT = 16 };

typedef struct {
    const char *name;
    uint8_t  kind, when, word_count, flags;
    uint32_t site;           /* 0 for a struct-field site: the target's base */
    uint32_t slot;           /* vtable rows */
    uint32_t original;       /* vtable rows: what the slot holds before any install; 0 unchecked */
    uint32_t callee;         /* call rows */
    uint32_t displaced[2];
    mhfu_hook_build_fn *build;   /* 0: a wrap shape, built here */
} hook_row_t;

static const hook_row_t k_rows[] = {
#include "hooks.gen.inc"
};
static_assert(sizeof(k_rows) / sizeof(k_rows[0]) == MHFU_HOOK_COUNT, "hooks.gen.h and .inc differ");

/* --- the records ---------------------------------------------------------------------- */

static int overlaps(uint32_t left_addr, int left_count, uint32_t right_addr, int right_count)
{
    return left_addr < right_addr + 4u * (uint32_t)right_count
           && right_addr < left_addr + 4u * (uint32_t)left_count;
}

static void set_owner(char *dst, const char *owner)
{
    strncpy(dst, owner, OWNER_LEN - 1);
    dst[OWNER_LEN - 1] = 0;
}

/* Another owner that holds or has queued a word of [addr, addr + 4 * word_count), or 0. */
static const char *other_owner(uint32_t addr, int word_count, const char *owner)
{
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++) {
        const hook_record_t *record = &g_hooks[hook_index];
        if (record->kind != HK_FREE && overlaps(addr, word_count, record->addr, record->word_count)
            && strncmp(record->owner, owner, OWNER_LEN - 1) != 0)
            return record->owner;
    }
    for (int queue_index = 0; queue_index < MAX_QUEUED; queue_index++) {
        const queued_t *queued = &g_queue[queue_index];
        if (queued->pending && overlaps(addr, word_count, queued->addr, queued->word_count)
            && strncmp(queued->owner, owner, OWNER_LEN - 1) != 0)
            return queued->owner;
    }
    return 0;
}

/* 1 when owner's code record covers exactly [addr, word_count) */
static int holds(uint32_t addr, int word_count, const char *owner)
{
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++) {
        const hook_record_t *record = &g_hooks[hook_index];
        if (record->kind == HK_CODE && record->addr == addr && record->word_count == word_count
            && strncmp(record->owner, owner, OWNER_LEN - 1) == 0)
            return 1;
    }
    return 0;
}

/* status, counted when it failed and logged with the holder a CONFLICT met */
static mhfu_hook_rc_t logged(mhfu_hook_rc_t status, uint32_t addr, const char *owner)
{
    if (status != MHFU_HOOK_OK) mhfu_status_add(MHFU_FW_STATUS_HOOKS_FAILED);
    if (status == MHFU_HOOK_CONFLICT)
        mhfu_log("[hook] CONFLICT @0x%08lx: '%s' wants it, held by '%s'",
                 (unsigned long)addr, owner, g_holder);
    return status;
}

static mhfu_hook_rc_t check_free(uint32_t addr, int word_count, const char *owner)
{
    g_holder = other_owner(addr, word_count, owner);
    return g_holder ? MHFU_HOOK_CONFLICT : MHFU_HOOK_OK;
}

/* The record for exactly [addr, word_count) of owner, made on first claim with the words
 * there now. */
static mhfu_hook_rc_t claim(uint8_t kind, uint32_t addr, int word_count, const char *owner,
                            hook_record_t **out)
{
    if (check_free(addr, word_count, owner) != MHFU_HOOK_OK) return MHFU_HOOK_CONFLICT;
    hook_record_t *free_rec = 0;
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++) {
        hook_record_t *record = &g_hooks[hook_index];
        if (record->kind == HK_FREE) { if (!free_rec) free_rec = record; continue; }
        if (!overlaps(addr, word_count, record->addr, record->word_count)) continue;
        if (record->kind == kind && record->addr == addr && record->word_count == word_count) {
            *out = record;
            return MHFU_HOOK_OK;
        }
        g_holder = record->owner;                      /* the same owner, another shape */
        return MHFU_HOOK_CONFLICT;
    }
    if (!free_rec) {
        mhfu_log("[hook] table full, '%s' refused @0x%08lx", owner, (unsigned long)addr);
        return MHFU_HOOK_NOSPACE;
    }
    free_rec->kind = kind;
    free_rec->word_count = (uint8_t)word_count;
    free_rec->addr = addr;
    for (int word_index = 0; word_index < word_count; word_index++)
        free_rec->original[word_index] = WORD(addr + 4u * word_index);
    set_owner(free_rec->owner, owner);
    *out = free_rec;
    return MHFU_HOOK_OK;
}

/* Highest address first, so a detour's delay-slot NOP is in place before its J. */
static void write_code(uint32_t addr, const uint32_t *words, int word_count)
{
    for (int word_index = word_count - 1; word_index >= 0; word_index--)
        mhfu_smc_patch_word(addr + 4u * word_index, words[word_index]);
}

/* Lowest address first, so the J goes before the NOP it needs. */
static void restore(hook_record_t *record)
{
    if (record->kind == HK_VTABLE) data_write(record->addr, record->original[0]);
    else for (int word_index = 0; word_index < record->word_count; word_index++)
        mhfu_smc_patch_word(record->addr + 4u * word_index, record->original[word_index]);
    mhfu_log("[hook] restored '%s' @0x%08lx", record->owner, (unsigned long)record->addr);
    record->kind = HK_FREE;
}

static void unqueue(uint32_t addr, const char *owner)
{
    for (int queue_index = 0; queue_index < MAX_QUEUED; queue_index++) {
        queued_t *queued = &g_queue[queue_index];
        if (queued->pending && queued->addr == addr
            && strncmp(queued->owner, owner, OWNER_LEN - 1) == 0)
            queued->pending = 0;
    }
}

/* Claims [addr, word_count) for owner and writes words now; the owner's own queued copy is
 * dropped. */
static mhfu_hook_rc_t patch_now(uint32_t addr, const uint32_t *words, int word_count,
                                const char *owner)
{
    hook_record_t *record;
    mhfu_hook_rc_t status = claim(HK_CODE, addr, word_count, owner, &record);
    if (status != MHFU_HOOK_OK) return status;
    unqueue(addr, owner);
    write_code(addr, words, word_count);
    mhfu_status_add(MHFU_FW_STATUS_HOOKS_OK);
    return MHFU_HOOK_OK;
}

/* --- wrappers ------------------------------------------------------------------------- */

static int same_wrap(const mhfu_wrap_t *left, const mhfu_wrap_t *right)
{
    if (left->pre != right->pre || left->call != right->call || left->post != right->post
        || left->pc != right->pc
        || left->tail_count != right->tail_count || left->resume != right->resume)
        return 0;
    for (int word_index = 0; word_index < left->tail_count; word_index++)
        if (left->tail[word_index] != right->tail[word_index]) return 0;
    return 1;
}

/* The cave's wrapper built from wrap, or 0. Its words are wrap's alone, so rows of one shape share
 * it (the four picker slots). */
static uint32_t wrapper_find(const mhfu_wrap_t *wrap)
{
    for (int wrapper_index = 0; wrapper_index < MAX_WRAPPERS; wrapper_index++) {
        const wrapper_rec_t *record = &g_wrappers[wrapper_index];
        if (record->wrapper && same_wrap(&record->wrap, wrap)) return record->wrapper;
    }
    return 0;
}

/* The cave's wrapper for addr built from wrap, reusing an identical one; 0 when full. */
static uint32_t wrapper_for(uint32_t addr, const mhfu_wrap_t *wrap)
{
    uint32_t wrapper = wrapper_find(wrap);
    if (wrapper) return wrapper;
    wrapper_rec_t *free_rec = 0;
    for (int wrapper_index = 0; wrapper_index < MAX_WRAPPERS && !free_rec; wrapper_index++)
        if (!g_wrappers[wrapper_index].wrapper) free_rec = &g_wrappers[wrapper_index];
    if (!free_rec) {
        mhfu_log("[hook] wrapper table full @0x%08lx", (unsigned long)addr);
        return 0;
    }
    wrapper = mhfu_wrap_build(wrap);
    if (!wrapper) { mhfu_log("[hook] code cave full @0x%08lx", (unsigned long)addr); return 0; }
    free_rec->wrap = *wrap;
    free_rec->wrapper = wrapper;
    return wrapper;
}

/* 1 while [addr, word_count) holds words. */
static int words_are(uint32_t addr, const uint32_t *words, int word_count)
{
    for (int word_index = 0; word_index < word_count; word_index++)
        if (WORD(addr + 4u * word_index) != words[word_index]) return 0;
    return 1;
}

/* --- the queue ------------------------------------------------------------------------ */

static mhfu_hook_rc_t queue(uint32_t addr, int word_count, const uint32_t *expect,
                            const uint32_t *word, const char *owner)
{
    queued_t *queued = 0;
    for (int queue_index = 0; queue_index < MAX_QUEUED && !queued; queue_index++)
        if (g_queue[queue_index].pending && g_queue[queue_index].addr == addr
            && strncmp(g_queue[queue_index].owner, owner, OWNER_LEN - 1) == 0)
            queued = &g_queue[queue_index];                       /* the owner's update */
    for (int queue_index = 0; queue_index < MAX_QUEUED && !queued; queue_index++)
        if (!g_queue[queue_index].pending) queued = &g_queue[queue_index];
    if (!queued) {
        mhfu_log("[hook] queue full, '%s' refused @0x%08lx", owner, (unsigned long)addr);
        return MHFU_HOOK_NOSPACE;
    }
    queued->addr = addr;
    queued->word_count = (uint8_t)word_count;
    queued->warned = 0;
    for (int word_index = 0; word_index < word_count; word_index++) {
        queued->expect[word_index] = expect[word_index];
        queued->word[word_index]   = word[word_index];
    }
    set_owner(queued->owner, owner);
    queued->pending = 1;
    return MHFU_HOOK_OK;
}

extern "C" void mhfu_hook_land_queued(void)
{
    lock();
    for (int queue_index = 0; queue_index < MAX_QUEUED; queue_index++) {
        queued_t *queued = &g_queue[queue_index];
        if (!queued->pending) continue;
        if (!words_are(queued->addr, queued->expect, queued->word_count)) {
            if (!queued->warned)
                mhfu_log("[hook] '%s' @0x%08lx waits: 0x%08lx is not the expected 0x%08lx",
                         queued->owner, (unsigned long)queued->addr,
                         (unsigned long)WORD(queued->addr), (unsigned long)queued->expect[0]);
            queued->warned = 1;
            continue;
        }
        queued->pending = 0;
        hook_record_t *record;
        mhfu_hook_rc_t status =
            claim(HK_CODE, queued->addr, queued->word_count, queued->owner, &record);
        if (status != MHFU_HOOK_OK) {
            mhfu_status_add(MHFU_FW_STATUS_HOOKS_FAILED);
            mhfu_log("[hook] dropped '%s' @0x%08lx: rc %d, held by '%s'", queued->owner,
                     (unsigned long)queued->addr, status,
                     status == MHFU_HOOK_CONFLICT ? g_holder : "-");
            continue;
        }
        write_code(queued->addr, queued->word, queued->word_count);
        mhfu_status_add(MHFU_FW_STATUS_HOOKS_OK);
        mhfu_log("[hook] quiet-patched '%s' @0x%08lx", queued->owner, (unsigned long)queued->addr);
    }
    unlock();
}

/* --- install ------------------------------------------------------------------------- */

/* What a code row displaces: its words, or a call row's `jal callee`. */
static void expected(const hook_row_t *row, uint32_t *expect)
{
    expect[0] = row->kind == ROW_CALL ? mips_jal(row->callee) : row->displaced[0];
    expect[1] = row->displaced[1];
}

/* 1 when target hands over the helpers row names and no other; `at` is a builder's, or a slot
 * wrapper's that is not to live in the code cave. */
static int fits(const hook_row_t *row, const mhfu_hook_target_t *target)
{
    const int flags = row->flags;
    if (!target->owner || !(flags & ROW_PRE) != !target->pre || !(flags & ROW_POST) != !target->post
        || !(flags & ROW_FUNC) != !target->call || !(flags & ROW_BASE) != !target->base
        || !(flags & ROW_AT) != !target->inputs)
        return 0;
    if (flags & ROW_AT) return target->at && target->cap > 0;
    return !target->at || (!row->build && row->kind == ROW_VTABLE && target->cap >= MHFU_WRAP_WORDS);
}

/* A wrap row's wrapper: around what a slot held (pc = it) or a call's callee, or over a detour's
 * displaced words; call_only calls the target's function instead. */
static void row_wrap(const hook_row_t *row, uint32_t addr, uint32_t original,
                     const mhfu_hook_target_t *target, mhfu_wrap_t *wrap)
{
    memset(wrap, 0, sizeof(*wrap));
    wrap->pre  = target->pre;
    wrap->post = target->post;
    wrap->pc   = row->kind == ROW_VTABLE ? original : addr;
    if (row->kind == ROW_DETOUR) {
        wrap->tail[0]    = row->displaced[0];
        wrap->tail[1]    = row->displaced[1];
        wrap->tail_count = 2;
        wrap->resume     = addr + 8;
    } else {
        wrap->call = (row->flags & ROW_FUNC) ? target->call : original;
    }
}

/* The stub row's patch at addr points at, standing in for original: a wrap row's wrapper (at
 * target->at, else in the cave) or what its builder builds; 0 when it does not fit. */
static uint32_t row_stub(const hook_row_t *row, uint32_t addr, uint32_t original,
                         const mhfu_hook_target_t *target)
{
    if (row->build) {
        uint32_t stub = row->build(original, target);
        mhfu_hook_flush_caches();
        return stub;
    }
    mhfu_wrap_t wrap;
    row_wrap(row, addr, original, target, &wrap);
    if (target->at)
        return mhfu_wrap_build_at(target->at, &wrap) ? (uint32_t)(uintptr_t)target->at : 0;
    return wrapper_for(addr, &wrap);
}

/* 1 the first time addr is met here, so a mismatch is logged once per address. */
static int first_mismatch(uint32_t addr)
{
    int slot = -1;
    for (int index = 0; index < MAX_WRAPPERS; index++) {
        if (g_mismatch_logged[index] == addr) return 0;
        if (!g_mismatch_logged[index] && slot < 0) slot = index;
    }
    if (slot >= 0) g_mismatch_logged[slot] = addr;
    return 1;
}

/* A call or detour row written now: over the displaced words, OK while the owner holds it. */
static mhfu_hook_rc_t write_at_once(const hook_row_t *row, uint32_t addr, const uint32_t *words,
                                    const char *owner)
{
    uint32_t expect[2];
    expected(row, expect);
    if (words_are(addr, expect, row->word_count))
        return patch_now(addr, words, row->word_count, owner);
    if (holds(addr, row->word_count, owner)) return MHFU_HOOK_OK;
    if (first_mismatch(addr))
        mhfu_log("[hook] '%s' @0x%08lx: found 0x%08lx, expected 0x%08lx", owner,
                 (unsigned long)addr, (unsigned long)WORD(addr), (unsigned long)expect[0]);
    return MHFU_HOOK_BADARG;
}

static mhfu_hook_rc_t install_code(const hook_row_t *row, uint32_t addr,
                                   const mhfu_hook_target_t *target)
{
    const char *owner = target->owner;
    if (row->when == WHEN_QUIET && holds(addr, row->word_count, owner)) return MHFU_HOOK_OK;
    mhfu_hook_rc_t status = check_free(addr, row->word_count, owner);
    if (status != MHFU_HOOK_OK) return status;
    uint32_t stub = row_stub(row, addr, row->kind == ROW_CALL ? row->callee : addr, target);
    if (!stub) return MHFU_HOOK_NOSPACE;
    uint32_t words[2] = {row->kind == ROW_CALL ? mips_jal(stub) : mips_j(stub), MIPS_NOP};
    if (row->when == WHEN_QUIET) {
        uint32_t expect[2];
        expected(row, expect);
        return queue(addr, row->word_count, expect, words, owner);
    }
    if (row->kind == ROW_WORD) return patch_now(addr, words, row->word_count, owner);
    return write_at_once(row, addr, words, owner);
}

/* What a slot stands for: what it held when owner claimed it, else what it holds. */
static uint32_t slot_original(uint32_t addr, const char *owner)
{
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++) {
        const hook_record_t *record = &g_hooks[hook_index];
        if (record->kind == HK_VTABLE && record->addr == addr
            && strncmp(record->owner, owner, OWNER_LEN - 1) == 0)
            return record->original[0];
    }
    return WORD(addr);
}

/* NOT_ORIGINAL for row's slot at addr, which holds found; logged once per slot. */
static mhfu_hook_rc_t not_original(const hook_row_t *row, uint32_t addr, uint32_t found)
{
    if (first_mismatch(addr))
        mhfu_log("[hook] %s @0x%08lx: found 0x%08lx, expected the original 0x%08lx", row->name,
                 (unsigned long)addr, (unsigned long)found, (unsigned long)row->original);
    return MHFU_HOOK_NOT_ORIGINAL;
}

/* A slot pointed at its row's stub, built around what the slot stands for. A row that names its
 * original takes the slot only while it stands for that original and holds it or the stub. */
static mhfu_hook_rc_t install_slot(const hook_row_t *row, uint32_t addr,
                                   const mhfu_hook_target_t *target)
{
    mhfu_hook_rc_t status = check_free(addr, 1, target->owner);
    if (status != MHFU_HOOK_OK) return status;
    const uint32_t original = slot_original(addr, target->owner);
    if (row->original && original != row->original) return not_original(row, addr, original);
    uint32_t stub = row_stub(row, addr, original, target);
    if (!stub) return MHFU_HOOK_NOSPACE;
    const uint32_t found = WORD(addr);
    if (row->original && found != original && found != stub) return not_original(row, addr, found);
    hook_record_t *record;
    status = claim(HK_VTABLE, addr, 1, target->owner, &record);
    if (status != MHFU_HOOK_OK) return status;
    data_write(addr, stub);
    mhfu_status_add(MHFU_FW_STATUS_HOOKS_OK);
    return status;
}

extern "C" uint32_t mhfu_hook_function(uint32_t original, const mhfu_hook_target_t *target)
{
    (void)original;
    return target->call;
}

extern "C" uint32_t mhfu_hook_address(mhfu_hook_id_t id, uint32_t base)
{
    if (id < 0 || id >= MHFU_HOOK_COUNT) return 0;
    return k_rows[id].site + base + k_rows[id].slot;
}

extern "C" mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t id, const mhfu_hook_target_t *target)
{
    if (id < 0 || id >= MHFU_HOOK_COUNT || !target || !fits(&k_rows[id], target))
        return MHFU_HOOK_BADARG;
    const hook_row_t *row = &k_rows[id];
    uint32_t addr = mhfu_hook_address(id, target->base);
    if (addr & 3) return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = row->kind == ROW_VTABLE ? install_slot(row, addr, target)
                                                    : install_code(row, addr, target);
    status = logged(status, addr, target->owner);
    unlock();
    return status;
}

extern "C" void mhfu_hook_release(const char *owner)
{
    if (!owner) return;
    lock();
    for (int queue_index = 0; queue_index < MAX_QUEUED; queue_index++)
        if (strncmp(g_queue[queue_index].owner, owner, OWNER_LEN - 1) == 0)
            g_queue[queue_index].pending = 0;
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++)
        if (g_hooks[hook_index].kind != HK_FREE
            && strncmp(g_hooks[hook_index].owner, owner, OWNER_LEN - 1) == 0)
            restore(&g_hooks[hook_index]);
    unlock();
}

/* --- internal.h ----------------------------------------------------------------------- */

extern "C" int mhfu_hook_pristine(mhfu_hook_id_t id, uint32_t base)
{
    if (id < 0 || id >= MHFU_HOOK_COUNT || k_rows[id].kind == ROW_VTABLE) return 0;
    uint32_t expect[2];
    expected(&k_rows[id], expect);
    return words_are(mhfu_hook_address(id, base), expect, k_rows[id].word_count);
}

extern "C" mhfu_hook_rc_t mhfu_hook_word(uint32_t addr, uint32_t word, const char *owner)
{
    if (!owner || (addr & 3)) return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(patch_now(addr, &word, 1, owner), addr, owner);
    unlock();
    return status;
}

extern "C" void mhfu_hook_release_all(void)
{
    lock();
    memset(g_queue, 0, sizeof(g_queue));
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++)
        if (g_hooks[hook_index].kind != HK_FREE) restore(&g_hooks[hook_index]);
    unlock();
}
