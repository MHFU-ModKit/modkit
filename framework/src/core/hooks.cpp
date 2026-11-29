/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Hook arbitration (hooks.h): every patched word or vtable slot has one owner and keeps its
 * original value for the release. Code patches that wait for a JIT-cold screen queue here and
 * the deferred thread lands them; detour and call wrappers are built once per address. */
#include <string.h>

#include "mhfu/hooks.h"
#include "mhfu/mips.h"
#include "mhfu/log.h"
#include "internal.h"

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
    uint32_t    addr;          /* 0: free */
    mhfu_wrap_t wrap;
    uint32_t    wrapper;
} wrapper_rec_t;

static hook_record_t g_hooks[MAX_HOOKS];
static queued_t      g_queue[MAX_QUEUED];
static wrapper_rec_t g_wrappers[MAX_WRAPPERS];
static uint32_t      g_mismatch_logged[MAX_WRAPPERS];   /* detour_now: addrs logged once */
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

/* --- the table ------------------------------------------------------------------------ */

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

/* rc, logging a CONFLICT with the holder the check met */
/* 1 when owner's record covers exactly [addr, word_count) */
static int holds(uint32_t addr, int word_count, const char *owner)
{
    for (int hook_index = 0; hook_index < MAX_HOOKS; hook_index++) {
        const hook_record_t *record = &g_hooks[hook_index];
        if (record->kind != HK_FREE && record->addr == addr && record->word_count == word_count
            && strncmp(record->owner, owner, OWNER_LEN - 1) == 0)
            return 1;
    }
    return 0;
}

static mhfu_hook_rc_t logged(mhfu_hook_rc_t status, uint32_t addr, const char *owner)
{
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

/* The wrapper already built for addr from w, or 0. */
static uint32_t wrapper_find(uint32_t addr, const mhfu_wrap_t *wrap)
{
    for (int wrapper_index = 0; wrapper_index < MAX_WRAPPERS; wrapper_index++) {
        const wrapper_rec_t *record = &g_wrappers[wrapper_index];
        if (record->addr == addr && same_wrap(&record->wrap, wrap)) return record->wrapper;
    }
    return 0;
}

/* The wrapper for addr built from w, reusing an identical one; 0 when full. */
static uint32_t wrapper_for(uint32_t addr, const mhfu_wrap_t *wrap)
{
    uint32_t wrapper = wrapper_find(addr, wrap);
    if (wrapper) return wrapper;
    wrapper_rec_t *free_rec = 0;
    for (int wrapper_index = 0; wrapper_index < MAX_WRAPPERS && !free_rec; wrapper_index++)
        if (!g_wrappers[wrapper_index].addr) free_rec = &g_wrappers[wrapper_index];
    if (!free_rec) {
        mhfu_log("[hook] wrapper table full @0x%08lx", (unsigned long)addr);
        return 0;
    }
    wrapper = mhfu_wrap_build(wrap);
    if (!wrapper) { mhfu_log("[hook] code cave full @0x%08lx", (unsigned long)addr); return 0; }
    free_rec->addr = addr;
    free_rec->wrap = *wrap;
    free_rec->wrapper = wrapper;
    return wrapper;
}

/* A word the wrapper cannot run displaced: any branch or jump, whose target or delay slot
 * would move. */
static int is_control(uint32_t word)
{
    uint32_t opcode = word >> 26, rs = (word >> 21) & 0x1F;
    if (opcode == 0x00) return (word & 0x3E) == 0x08;             /* jr, jalr */
    if (opcode == 0x01) return 1;                                 /* REGIMM branches */
    if (opcode >= 0x02 && opcode <= 0x07) return 1;                   /* j, jal, beq..bgtz */
    if (opcode >= 0x14 && opcode <= 0x17) return 1;                   /* branch-likely */
    if ((opcode == 0x11 || opcode == 0x12) && rs == 0x08) return 1;   /* bc1x, VFPU bvf/bvt */
    return 0;
}

static void detour_wrap(mhfu_wrap_t *wrap, uint32_t addr, uint32_t expect0, uint32_t expect1,
                        mhfu_wrap_fn pre)
{
    memset(wrap, 0, sizeof(*wrap));
    wrap->pre     = pre;
    wrap->pc      = addr;
    wrap->tail[0] = expect0;
    wrap->tail[1] = expect1;
    wrap->tail_count  = 2;
    wrap->resume  = addr + 8;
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
        int match = 1, placed = 1;
        for (int word_index = 0; word_index < queued->word_count; word_index++) {
            match  &= WORD(queued->addr + 4u * word_index) == queued->expect[word_index];
            placed &= WORD(queued->addr + 4u * word_index) == queued->word[word_index];
        }
        /* re-queued, landed */
        if (placed && !match && holds(queued->addr, queued->word_count, queued->owner)) {
            queued->pending = 0;
            continue;
        }
        if (!match) {
            if (!queued->warned)
                mhfu_log("[hook] '%s' @0x%08lx waits: 0x%08lx is not the expected 0x%08lx",
                         queued->owner, (unsigned long)queued->addr,
                         (unsigned long)WORD(queued->addr), (unsigned long)queued->expect[0]);
            queued->warned = 1;
            continue;
        }
        queued->pending = 0;
        hook_record_t *record;
        mhfu_hook_rc_t status = claim(HK_CODE, queued->addr, queued->word_count, queued->owner, &record);
        if (status != MHFU_HOOK_OK) {
            mhfu_log("[hook] dropped '%s' @0x%08lx: rc %d, held by '%s'", queued->owner,
                     (unsigned long)queued->addr, status,
                     status == MHFU_HOOK_CONFLICT ? g_holder : "-");
            continue;
        }
        write_code(queued->addr, queued->word, queued->word_count);
        mhfu_log("[hook] quiet-patched '%s' @0x%08lx", queued->owner, (unsigned long)queued->addr);
    }
    unlock();
}

/* --- hooks.h -------------------------------------------------------------------------- */

extern "C" mhfu_hook_rc_t mhfu_hook_vtable(uint32_t slot_addr, uint32_t wrapper_address,
                                          const char *owner)
{
    if (!owner || (slot_addr & 3)) return MHFU_HOOK_BADARG;
    lock();
    hook_record_t *record;
    mhfu_hook_rc_t status =
        logged(claim(HK_VTABLE, slot_addr, 1, owner, &record), slot_addr, owner);
    if (status == MHFU_HOOK_OK) data_write(slot_addr, wrapper_address);
    unlock();
    return status;
}

extern "C" mhfu_hook_rc_t mhfu_hook_word(uint32_t addr, uint32_t word, const char *owner)
{
    if (!owner || (addr & 3)) return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(patch_now(addr, &word, 1, owner), addr, owner);
    unlock();
    return status;
}

extern "C" mhfu_hook_rc_t mhfu_hook_word_when_quiet(uint32_t addr, uint32_t expect,
                                                     uint32_t word, const char *owner)
{
    if (!owner || (addr & 3)) return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(check_free(addr, 1, owner), addr, owner);
    if (status == MHFU_HOOK_OK) status = queue(addr, 1, &expect, &word, owner);
    unlock();
    return status;
}

extern "C" mhfu_hook_rc_t mhfu_hook_call(uint32_t call_site, uint32_t orig_target,
                                         mhfu_wrap_fn pre, mhfu_wrap_fn post,
                                         const char *owner)
{
    if (!owner || (!pre && !post) || (call_site & 3) || !orig_target || (orig_target & 3))
        return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(check_free(call_site, 1, owner), call_site, owner);
    if (status == MHFU_HOOK_OK) {
        mhfu_wrap_t wrap;
        memset(&wrap, 0, sizeof(wrap));
        wrap.pre  = pre;
        wrap.call = orig_target;
        wrap.post = post;
        wrap.pc   = call_site;
        uint32_t wrapper = wrapper_for(call_site, &wrap);
        uint32_t expect = mips_jal(orig_target), word = mips_jal(wrapper);
        status = wrapper ? queue(call_site, 1, &expect, &word, owner) : MHFU_HOOK_NOSPACE;
    }
    unlock();
    return status;
}

extern "C" mhfu_hook_rc_t mhfu_hook_detour(uint32_t addr, uint32_t expect0, uint32_t expect1,
                                           mhfu_wrap_fn pre, const char *owner)
{
    if (!owner || !pre || (addr & 3) || is_control(expect0) || is_control(expect1))
        return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(check_free(addr, 2, owner), addr, owner);
    if (status == MHFU_HOOK_OK) {
        mhfu_wrap_t wrap;
        detour_wrap(&wrap, addr, expect0, expect1, pre);
        uint32_t wrapper = wrapper_for(addr, &wrap);
        const uint32_t expect[2] = {expect0, expect1}, word[2] = {mips_j(wrapper), MIPS_NOP};
        status = wrapper ? queue(addr, 2, expect, word, owner) : MHFU_HOOK_NOSPACE;
    }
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

extern "C" mhfu_hook_rc_t mhfu_hook_detour_now(uint32_t addr, uint32_t expect0,
                                               uint32_t expect1, mhfu_wrap_fn pre,
                                               const char *owner)
{
    if (!owner || !pre || (addr & 3) || is_control(expect0) || is_control(expect1))
        return MHFU_HOOK_BADARG;
    lock();
    mhfu_hook_rc_t status = logged(check_free(addr, 2, owner), addr, owner);
    if (status == MHFU_HOOK_OK) {
        mhfu_wrap_t wrap;
        detour_wrap(&wrap, addr, expect0, expect1, pre);
        uint32_t built = wrapper_find(addr, &wrap);
        uint32_t word0 = WORD(addr), word1 = WORD(addr + 4);
        if (built && word0 == mips_j(built)) {
            status = MHFU_HOOK_OK;                                    /* still ours */
        } else if (word0 == expect0 && word1 == expect1) {
            uint32_t wrapper = wrapper_for(addr, &wrap);
            const uint32_t word[2] = {mips_j(wrapper), MIPS_NOP};
            status = wrapper ? logged(patch_now(addr, word, 2, owner), addr, owner)
                             : MHFU_HOOK_NOSPACE;
        } else {
            status = MHFU_HOOK_BADARG;
            int seen = 0, slot = -1;
            for (int wrapper_index = 0; wrapper_index < MAX_WRAPPERS; wrapper_index++) {
                if (g_mismatch_logged[wrapper_index] == addr) seen = 1;
                if (!g_mismatch_logged[wrapper_index] && slot < 0) slot = wrapper_index;
            }
            if (!seen) {
                mhfu_log("[hook] '%s' detour @0x%08lx: found 0x%08lx 0x%08lx, expected "
                         "0x%08lx 0x%08lx", owner, (unsigned long)addr, (unsigned long)word0,
                         (unsigned long)word1, (unsigned long)expect0, (unsigned long)expect1);
                if (slot >= 0) g_mismatch_logged[slot] = addr;
            }
        }
    }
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
