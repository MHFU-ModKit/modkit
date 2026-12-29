/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Loads a second big-monster AI overlay into a fresh slot, relocated with mhfu_ovl_relocate.
 */
#include "mhfu/bigmon_overlay.h"
#include "mhfu/call.h"
#include "mhfu/ovl_reloc.h"
#include "mhfu/log.h"
#include "addresses.gen.h"

#include <pspmodulemgr.h>      /* PSP_MEMORY_PARTITION_USER */
#include <pspsysmem.h>
#include <pspiofilemgr.h>
#include <psputils.h>          /* sceKernelDcacheWritebackAll, sceKernelIcacheInvalidateAll */
#include <pspsuspend.h>        /* sceKernelVolatileMemLock */
#include <string.h>

/* PPSSPP memory=64 extra RAM, from the user partition's end, which the 32 MB game
 * never touches: a persistent home, bump-allocated 64 KB-aligned. Emulator only. */
static uint32_t g_xram_bump = MHFU_USER_RAM_END;

struct Room { uint32_t base; int placement; SceUID uid; };
enum { NATIVE = -1, PARTITION, EXTRA_RAM, VOLATILE };

/* size bytes of partition 2, else of extra RAM (memory=64 grows RAM but not the partition's
 * allocator); give_back() takes the newest room first. */
static bool take_room(const char *name, uint32_t size, Room *room)
{
    static const int k_ends[] = { PSP_SMEM_High, PSP_SMEM_Low };
    for (int end : k_ends) {
        SceUID uid = sceKernelAllocPartitionMemory(PSP_MEMORY_PARTITION_USER, name, end, size, 0);
        if (uid < 0) continue;
        *room = { (uint32_t)sceKernelGetBlockHeadAddr(uid), PARTITION, uid };
        return true;
    }
    uint32_t candidate = (g_xram_bump + 0xFFFFu) & ~0xFFFFu;
    if (candidate + size > MHFU_EXTRA_RAM_END) return false;
    volatile uint32_t *probe = (volatile uint32_t *)candidate;
    uint32_t save = *probe; *probe = 0xA5C3F00Du;
    bool mapped = *probe == 0xA5C3F00Du; *probe = save;
    if (!mapped) return false;
    g_xram_bump = candidate + size;
    *room = { candidate, EXTRA_RAM, -1 };
    return true;
}

static void give_back(const Room *room)
{
    if (room->placement == PARTITION) sceKernelFreePartitionMemory(room->uid);
    else if (room->placement == EXTRA_RAM) g_xram_bump = room->base;
    else if (room->placement == VOLATILE) sceKernelVolatileMemUnlock(0);
}

/* A placed overlay stays for the session; a repeated call returns the same region. */
static int               g_placed = 0;
static mhfu_ovl_region_t g_region;

int mhfu_ovl_load_relocated(const char *path, mhfu_ovl_region_t *out)
{
    if (!path || !out) return -1;
    if (g_placed) { *out = g_region; return 0; }
    memset(out, 0, sizeof(*out));

    SceUID file = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (file < 0) { mhfu_log("[bigmon_ovl] open FAILED %s rc=0x%08X", path, file); return -2; }

    SceOff file_size = sceIoLseek(file, 0, PSP_SEEK_END);
    sceIoLseek(file, 0, PSP_SEEK_SET);
    if (file_size < (SceOff)sizeof(mhfu_ovl_header_t)) {
        sceIoClose(file); mhfu_log("[bigmon_ovl] too small"); return -3;
    }

    /* the header sizes the footprint [load, bss end); the file's tail past data is disc padding */
    mhfu_ovl_header_t hdr;
    if (sceIoRead(file, &hdr, sizeof(hdr)) != (int)sizeof(hdr) ||
        memcmp(hdr.magic, "MWo3", 4) != 0) {
        sceIoClose(file); mhfu_log("[bigmon_ovl] bad MWo3 header"); return -4;
    }
    uint32_t img_size  = (uint32_t)sizeof(hdr) + hdr.text_size + hdr.data_size;
    uint32_t foot_size = img_size + hdr.bss_size;
    if ((SceOff)img_size > file_size) { sceIoClose(file); mhfu_log("[bigmon_ovl] truncated"); return -3; }

    /* footprint plus 64 KB alignment slack */
    uint32_t need = foot_size + 0x10000;
    mhfu_log("[bigmon_ovl] need=%uKB  user maxfree=%uKB totalfree=%uKB",
             (unsigned)(need / 1024), (unsigned)(sceKernelMaxFreeMemSize() / 1024),
             (unsigned)(sceKernelTotalFreeMemSize() / 1024));
    /* Placement, first that fits: the native em slot when empty (a small-monster quest; delta 0,
     * so the added monster's own overlay pointer resolves with no rebind; an occupied slot is
     * kept), take_room's, and last volatile RAM, which the game reclaims when streaming. */
    Room room = { hdr.load_address, NATIVE, -1 };
    if (*(volatile uint32_t *)hdr.load_address != 0 && !take_room("mhfu_bigmon_ovl", need, &room)) {
        void *volatile_ptr = 0; int volatile_size = 0;
        int volatile_status = sceKernelVolatileMemLock(0, &volatile_ptr, &volatile_size);
        if (volatile_status < 0 || !volatile_ptr || (uint32_t)volatile_size < need) {
            sceIoClose(file);
            mhfu_log("[bigmon_ovl] alloc FAILED (no part2, no extra RAM, volatile rc=0x%08X)", volatile_status);
            return -5;
        }
        room = { (uint32_t)volatile_ptr, VOLATILE, -1 };
    }
    mhfu_log("[bigmon_ovl] room @0x%08X (%s)", (unsigned)room.base,
             room.placement == NATIVE ? "the free em slot" :
             room.placement == VOLATILE ? "volatile, reclaimed on streaming" : "kept");
    /* new_load >= room.base with (new_load - load) 64 KB-aligned */
    uint32_t lo16 = hdr.load_address & 0xFFFF;
    uint32_t new_load = ((room.base - lo16 + 0xFFFF) & ~0xFFFFu) + lo16;
    if (new_load < room.base) new_load += 0x10000;
    int32_t  delta = (int32_t)(new_load - hdr.load_address);          /* multiple of 0x10000 */

    /* zero the footprint (bss), then read header, text and data to their placed VA */
    memset((void *)new_load, 0, foot_size);
    int read_size = sceIoRead(file, (void *)(new_load + sizeof(hdr)), img_size - sizeof(hdr));
    sceIoClose(file);
    if (read_size != (int)(img_size - sizeof(hdr))) {
        give_back(&room);
        mhfu_log("[bigmon_ovl] read FAILED rc=0x%08X", read_size);
        return -6;
    }
    memcpy((void *)new_load, &hdr, sizeof(hdr));

    Room scratch;
    uint32_t scratch_size = mhfu_ovl_scratch_size(hdr.text_size);
    if (!take_room("mhfu_ovl_scratch", scratch_size, &scratch)) scratch = { 0, NATIVE, -1 };
    mhfu_ovl_reloc_stats_t reloc_stats =
        mhfu_ovl_relocate((void *)new_load, img_size, delta, (void *)scratch.base, scratch_size);
    give_back(&scratch);
    if (!reloc_stats.ok) {
        give_back(&room);
        mhfu_log("[bigmon_ovl] relocate FAILED (delta=0x%08X scratch=0x%08X)", (unsigned)delta,
                 (unsigned)scratch.base);
        return -7;
    }

    /* new code: write back dcache, invalidate icache */
    sceKernelDcacheWritebackAll();
    sceKernelIcacheInvalidateAll();

    const mhfu_ovl_header_t *moved = (const mhfu_ovl_header_t *)new_load;
    out->uid       = room.uid;
    out->delta     = delta;
    out->new_load  = reloc_stats.new_base;
    out->img_size  = img_size;
    out->foot_size = foot_size;
    out->si_start  = moved->static_init_start;
    out->si_end    = moved->static_init_end;

    mhfu_log("[bigmon_ovl] '%s' placed load=0x%08X delta=0x%08X "
             "(jump=%u hi=%u data=%u) si=[0x%08X,0x%08X)",
             hdr.name, (unsigned)reloc_stats.new_base, (unsigned)delta,
             (unsigned)reloc_stats.n_jump, (unsigned)reloc_stats.n_hi, (unsigned)reloc_stats.n_data,
             (unsigned)out->si_start, (unsigned)out->si_end);
    g_region = *out; g_placed = 1;
    return 0;
}

/* Calls each pointer in [si_start, si_end) (MWCC's static-initializer list) that lands
 * inside the placed footprint. */
extern "C" void mhfu_ovl_run_static_inits(const mhfu_ovl_region_t *region)
{
    if (!region || region->si_start >= region->si_end) return;
    uint32_t count = 0;
    for (uint32_t cursor = region->si_start; cursor < region->si_end; cursor += 4) {
        uint32_t initializer = *(volatile uint32_t *)cursor;
        if (initializer >= region->new_load && initializer < region->new_load + region->foot_size) {
            mhfu_call(initializer);
            count++;
        }
    }
    mhfu_log("[bigmon_ovl] ran %u static-initializers", (unsigned)count);
}
