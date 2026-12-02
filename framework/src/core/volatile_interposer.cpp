/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Real-PSP volatile interposer: wraps the game's volatile Lock/Unlock import stubs and
 * carves the top of the game's own lock for the relocate PACs.
 */
#include "xram.h"
#include "mhfu/log.h"
#include "mhfu/world.h"        /* ms0 gate, screen state, area index */
#include "mhfu/mips.h"
#include "internal.h"
#include "addresses.gen.h"

#include <pspiofilemgr.h>
#include <psputils.h>          /* sceKernelDcacheWritebackRange */
#include <pspsuspend.h>        /* sceKernelVolatileMemLock */

/* The game calls the blocking Lock, not TryLock. Wrappers log each call to a ring the
 * poll thread drains, since the calls come mid-load where ms0 I/O is unsafe. */
typedef struct { uint8_t kind; uint8_t scr; uint16_t area;
                 uint32_t a0, ptr, size; int32_t result; uint32_t seq; } vol_evt_t;
#define VOL_RING 32
static vol_evt_t        g_vol_ring[VOL_RING];
static volatile uint32_t g_vol_head, g_vol_tail;   /* game thread pushes, poll drains */
static uint32_t          g_vol_seq;
static int               g_vol_installed;

static const char k_owner[] = "mhfu_vol";

static void vol_push(uint8_t kind, uint32_t a0, uint32_t ptr, uint32_t size, int status)
{
    uint32_t head = g_vol_head;
    vol_evt_t *event = &g_vol_ring[head % VOL_RING];
    event->kind = kind; event->a0 = a0; event->ptr = ptr; event->size = size; event->result = status;
    event->scr = mhfu_world_screen_state(); event->area = mhfu_world_area_index(); event->seq = ++g_vol_seq;
    g_vol_head = head + 1;                              /* publish after fill */
}

/* The game locks the whole partition once at quest depart and never unlocks. Right
 * after its Lock returns (held, on the game thread) we stage the relocate PACs into the
 * top and hand the game a smaller size. Touch volatile only inside that held window. */
static int      g_proxy_enabled = 1;
static uint32_t g_proxy_reserved;       /* bytes carved off the top, 0 = transparent */
static int      g_proxy_done;

/* Read a PAC into [dst, dst+cap); its size, 0 on failure. */
static uint32_t proxy_read_pac(const char *path, uint32_t dst, uint32_t cap)
{
    SceUID file = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (file < 0) { mhfu_xram_log("[proxy] open FAILED %s rc=0x%08X", path, (unsigned)file); return 0; }
    SceOff end_offset = sceIoLseek(file, 0, PSP_SEEK_END);
    sceIoLseek(file, 0, PSP_SEEK_SET);
    uint32_t file_size = (uint32_t)end_offset;
    if (file_size < 0x40 || file_size > cap) {
        sceIoClose(file);
        mhfu_xram_log("[proxy] %s size=%uB > cap=%uB -> skip", path, (unsigned)file_size, (unsigned)cap);
        return 0;
    }
    int read_size = sceIoRead(file, (void *)dst, (int)file_size);
    sceIoClose(file);
    if (read_size != (int)file_size) { mhfu_xram_log("[proxy] read short rc=0x%08X", (unsigned)read_size); return 0; }
    sceKernelDcacheWritebackRange((void *)dst, file_size);
    return file_size;
}

/* Stage unstaged relocate entries into the top of the lock and point their buf there.
 * Returns the bytes reserved, 0 to stay transparent. */
static uint32_t proxy_stage(uint32_t lock_base, uint32_t lock_size)
{
    if (!g_proxy_enabled || g_proxy_done) return g_proxy_reserved;
    uint32_t reserve = 0;                          /* grown sizes, 16 KB-aligned */
    for (int slot = 0; slot < MHFU_INJECT_MAX; slot++) {
        inject_entry_t *entry = &mhfu_inject_tab[slot];
        if (!entry->used || !entry->relocate || entry->ready) continue;
        SceUID file = sceIoOpen(entry->path, PSP_O_RDONLY, 0);
        if (file < 0) continue;
        uint32_t file_size = (uint32_t)sceIoLseek(file, 0, PSP_SEEK_END);
        sceIoClose(file);
        reserve += (file_size + 0x3FFFu) & ~0x3FFFu;
    }
    if (reserve == 0) return 0;
    if (reserve > lock_size / 2) {                 /* never take more than half */
        mhfu_xram_log("[proxy] reserve=%uKB too big for %uKB -> stay transparent",
                      (unsigned)(reserve / 1024), (unsigned)(lock_size / 1024));
        g_proxy_done = 1;
        return 0;
    }
    uint32_t bump = lock_base + lock_size - reserve;
    mhfu_xram_log("[proxy] reserve=%uKB top=[0x%08X,0x%08X) game gets [0x%08X,0x%08X)",
                  (unsigned)(reserve / 1024), (unsigned)bump, (unsigned)(lock_base + lock_size),
                  (unsigned)lock_base, (unsigned)bump);
    for (int slot = 0; slot < MHFU_INJECT_MAX; slot++) {
        inject_entry_t *entry = &mhfu_inject_tab[slot];
        if (!entry->used || !entry->relocate || entry->ready) continue;
        uint32_t cap = (lock_base + lock_size) - bump;
        uint32_t file_size = proxy_read_pac(entry->path, bump, cap);
        if (!file_size) continue;
        mhfu_inject_relocate_ready(entry, bump, (file_size + 0x3FFFu) & ~0x3FFFu, file_size);
        mhfu_xram_log("[proxy] staged file=%u grown=%uB @0x%08X (volatile top)",
                      (unsigned)entry->file_id, (unsigned)file_size, (unsigned)bump);
        bump += entry->edited_capacity;
    }
    g_proxy_reserved = reserve;
    g_proxy_done = 1;
    return reserve;
}

/* Same ABI as the stubs, so the return lands in the game caller. Game thread, maybe
 * mid-load: log only through the ring. */
extern "C" int mhfu_vol_lock(int unk, void **pptr, int *psize)
{
    int status = sceKernelVolatileMemLock(unk, pptr, psize);
    if (status >= 0 && pptr && psize) {
        uint32_t base = (uint32_t)(uintptr_t)*pptr;
        uint32_t full = (uint32_t)*psize;
        uint32_t reserve = proxy_stage(base, full);
        if (reserve) {
            *psize = full - reserve;                         /* the game gets the bottom */
            vol_push(3, (uint32_t)unk, base, *psize, status);   /* 3 = shrunk */
        } else {
            vol_push(1, (uint32_t)unk, base, full, status);
        }
    } else {
        vol_push(1, (uint32_t)unk, 0, 0, status);
    }
    return status;
}
extern "C" int mhfu_vol_unlock(int unk)
{
    int status = sceKernelVolatileMemUnlock(unk);
    vol_push(2, (uint32_t)unk, 0, 0, status);
    return status;
}

/* Real PSP only, idempotent. The delay slot (the resolved syscall) becomes a NOP before
 * the jump goes in, so the stub is never a jump plus a stale syscall. */
extern "C" void mhfu_vol_install(void)
{
    if (g_vol_installed) return;
    if (!mhfu_xram_mode) mhfu_xram_init();
    if (mhfu_xram_mode != XRAM_VOLATILE) return;
    /* direct until checked on a real PSP; rows volatile_lock and volatile_unlock (hooks.toml) */
    mhfu_hook_word(MHFU_VOLATILE_LOCK   + 4, MIPS_NOP, k_owner);
    mhfu_hook_word(MHFU_VOLATILE_LOCK,       mips_j((uint32_t)(uintptr_t)&mhfu_vol_lock),   k_owner);
    mhfu_hook_word(MHFU_VOLATILE_UNLOCK + 4, MIPS_NOP, k_owner);
    mhfu_hook_word(MHFU_VOLATILE_UNLOCK,     mips_j((uint32_t)(uintptr_t)&mhfu_vol_unlock), k_owner);
    g_vol_installed = 1;
    mhfu_xram_log("[vobs] installed: Lock stub 0x%08X -> 0x%08X, Unlock stub 0x%08X -> 0x%08X",
                  (unsigned)MHFU_VOLATILE_LOCK,   (unsigned)(uintptr_t)&mhfu_vol_lock,
                  (unsigned)MHFU_VOLATILE_UNLOCK, (unsigned)(uintptr_t)&mhfu_vol_unlock);
}

/* Poll thread: drain the ring once ms0 is safe, so calls made during a load are kept. */
extern "C" void mhfu_vol_flush(void)
{
    if (!g_vol_installed || !mhfu_world_ms0_io_safe()) return;
    while (g_vol_tail != g_vol_head) {
        vol_evt_t *event = &g_vol_ring[g_vol_tail % VOL_RING];
        if (event->kind == 1)
            mhfu_xram_log("[vobs] #%u LOCK(unk=%u) -> rc=0x%08X ptr=0x%08X size=%uKB @scr=%u area=%u",
                          (unsigned)event->seq, (unsigned)event->a0, (unsigned)event->result, (unsigned)event->ptr,
                          (unsigned)(event->size / 1024), (unsigned)event->scr, (unsigned)event->area);
        else if (event->kind == 3)
            mhfu_xram_log("[vobs] #%u LOCK SHRUNK(unk=%u) -> game gets base=0x%08X size=%uKB "
                          "(we reserved %uKB top) @scr=%u area=%u",
                          (unsigned)event->seq, (unsigned)event->a0, (unsigned)event->ptr,
                          (unsigned)(event->size / 1024), (unsigned)(g_proxy_reserved / 1024),
                          (unsigned)event->scr, (unsigned)event->area);
        else
            mhfu_xram_log("[vobs] #%u UNLOCK(unk=%u) -> rc=0x%08X @scr=%u area=%u",
                          (unsigned)event->seq, (unsigned)event->a0, (unsigned)event->result,
                          (unsigned)event->scr, (unsigned)event->area);
        g_vol_tail++;
    }
}
