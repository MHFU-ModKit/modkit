/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Extra RAM for injected files: PPSSPP's raw memory=64 window, or on a real PSP the
 * 4 MB volatile partition; small files that must outlive a quest take partition blocks. Also
 * the real-PSP diagnostics log both inject files use.
 */
#include "xram.h"
#include "mhfu/log.h"
#include "mhfu/world.h"        /* mhfu_world_ms0_io_safe */
#include "internal.h"
#include "addresses.gen.h"

#include <pspiofilemgr.h>
#include <string.h>
#include <stdio.h>             /* vsnprintf */
#include <pspsysmem.h>         /* sceKernelMaxFreeMemSize */
#include <pspsuspend.h>        /* sceKernelVolatileMemTryLock */
#include <stdarg.h>

static uint32_t g_xram_bump = MHFU_INJECT_XRAM;   /* raw-mode bump */

void mhfu_xram_log(const char *fmt, ...)
{
    /* never during savedata: the memory-stick driver is not reentrant */
    if (!mhfu_world_ms0_io_safe()) return;
    char line[224];
    va_list args;
    va_start(args, fmt);
    int length = vsnprintf(line, sizeof(line) - 2, fmt, args);
    va_end(args);
    if (length < 0) return;
    if (length > (int)sizeof(line) - 2) length = (int)sizeof(line) - 2;
    line[length++] = '\n';
    line[length] = 0;
    SceUID file = sceIoOpen("ms0:/PSP/mhfu_brute_debug.txt",
                          PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0777);
    if (file >= 0) { sceIoWrite(file, line, length); sceIoClose(file); }
}

/* Real PSP: xram is the volatile partition, never a grown user partition
 * (CFW "Use Extra Memory: Forced" crashes MHFU at boot). Holding the lock can block
 * the game's own volatile users (savedata, utility dialogs). */
int             mhfu_xram_mode;
static uint32_t g_vol_base, g_vol_size, g_vol_bump;   /* our volatile lock */
static int      g_vol_locked;                         /* 0 never tried, 1 held, -1 last try failed */

/* Write-probe a word. Faults on a real PSP, so call only behind the maxfree gate. */
static int xram_raw_probe(uint32_t addr)
{
    volatile uint32_t *probe_ptr = (volatile uint32_t *)addr;
    uint32_t save = *probe_ptr; *probe_ptr = 0xA5C30F04u;
    int ok = (*probe_ptr == 0xA5C30F04u); *probe_ptr = save;
    return ok;
}

/* More than 32 MB free happens only under PPSSPP memory=64, so the raw probe runs
 * only there. Volatile is not locked here, only on first alloc. */
extern "C" void mhfu_xram_init(void)
{
    if (mhfu_xram_mode) return;
    uint32_t maxfree = (uint32_t)sceKernelMaxFreeMemSize();
    mhfu_xram_log("[xram] platform decide: maxfree=%uKB totalfree=%uKB",
                  (unsigned)(maxfree / 1024),
                  (unsigned)(sceKernelTotalFreeMemSize() / 1024));
    if (maxfree > 0x02000000u && xram_raw_probe(MHFU_INJECT_XRAM)) {
        mhfu_xram_mode = XRAM_RAW;
        g_xram_bump = MHFU_INJECT_XRAM;
        mhfu_log("[inject] xram = RAW window 0x%08X (emulator, %uMB free)",
                 MHFU_INJECT_XRAM, (unsigned)(maxfree / (1024 * 1024)));
        mhfu_xram_log("[xram] mode=RAW 0x%08X (emulator)", MHFU_INJECT_XRAM);
    } else {
        mhfu_xram_mode = XRAM_VOLATILE;
        mhfu_log("[inject] xram = VOLATILE 4MB (hardware-safe; locked on first use)");
        mhfu_xram_log("[xram] mode=VOLATILE (hardware; lock deferred)");
    }
}

/* Lock the volatile partition. Only success is cached; a busy lock is retried next call. */
static int volatile_ensure(void)
{
    if (g_vol_locked > 0) return 1;
    void *ptr = 0; int size = 0;
    int status = sceKernelVolatileMemTryLock(0, &ptr, &size);
    if (status < 0 || !ptr || size <= 0) {
        if (g_vol_locked != -1)
            mhfu_xram_log("[xram] VOLATILE TryLock busy rc=0x%08X (game holds it) -> retry",
                          (unsigned)status);
        g_vol_locked = -1;
        return 0;
    }
    g_vol_base = (uint32_t)(uintptr_t)ptr;
    g_vol_size = (uint32_t)size;
    g_vol_bump = g_vol_base;
    g_vol_locked = 1;
    mhfu_xram_log("[xram] VOLATILE lock ok base=0x%08X size=%uKB",
                  (unsigned)g_vol_base, (unsigned)(g_vol_size / 1024));
    return 1;
}

extern "C" uint32_t mhfu_xram_alloc(uint32_t bytes)
{
    if (!mhfu_xram_mode) mhfu_xram_init();

    if (mhfu_xram_mode == XRAM_RAW) {
        uint32_t address = (g_xram_bump + 15u) & ~15u;
        if (address + bytes > MHFU_EXTRA_RAM_END) return 0;
        if (!xram_raw_probe(address)) return 0;
        g_xram_bump = address + bytes;
        return address;
    }
    /* volatile, never the game heap: address high partition-2 alloc lands inside it and
     * runs the game out of memory mid-quest */
    if (!volatile_ensure()) return 0;
    uint32_t address = (g_vol_bump + 15u) & ~15u;
    if (address + bytes > g_vol_base + g_vol_size) {
        mhfu_xram_log("[xram] VOLATILE exhausted need=%uKB used=%uKB cap=%uKB",
                      (unsigned)(bytes / 1024), (unsigned)((g_vol_bump - g_vol_base) / 1024),
                      (unsigned)(g_vol_size / 1024));
        return 0;
    }
    g_vol_bump = address + bytes;
    mhfu_xram_log("[xram] VOLATILE alloc need=%uKB addr=0x%08X (used=%uKB/%uKB)",
                  (unsigned)(bytes / 1024), (unsigned)address,
                  (unsigned)((g_vol_bump - g_vol_base) / 1024), (unsigned)(g_vol_size / 1024));
    return address;
}

/* path opened for a file of at least 0x40 bytes: the file and its *size; < 0 when not, logged. */
static SceUID open_sized(const char *path, uint32_t *size)
{
    SceUID file = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (file < 0) {
        mhfu_log("[xram] open FAILED %s rc=0x%08X", path, (unsigned)file);
        return file;
    }
    *size = (uint32_t)sceIoLseek(file, 0, PSP_SEEK_END);
    sceIoLseek(file, 0, PSP_SEEK_SET);
    if (*size < 0x40) {
        sceIoClose(file);
        mhfu_log("[xram] %s too small (%uB)", path, (unsigned)*size);
        return -1;
    }
    return file;
}

/* The file's length bytes into dst, file closed; length, 0 on a short read. */
static uint32_t read_close(SceUID file, const char *path, void *dst, uint32_t length)
{
    int read_size = sceIoRead(file, dst, (int)length);
    sceIoClose(file);
    if (read_size != (int)length) {
        mhfu_log("[xram] read short %s rc=0x%08X", path, (unsigned)read_size);
        return 0;
    }
    return length;
}

extern "C" uint32_t mhfu_xram_read(const char *path, uint32_t *address_ptr, uint32_t *cap)
{
    uint32_t file_size;
    SceUID file = open_sized(path, &file_size);
    if (file < 0) return 0;
    if (!*address_ptr || file_size > *cap) {
        uint32_t capacity = (file_size + 0xFFFu) & ~0xFFFu;
        uint32_t address = mhfu_xram_alloc(capacity);
        if (!address) {
            sceIoClose(file);
            mhfu_log("[xram] exhausted (need %uKB)", (unsigned)(capacity / 1024));
            return 0;
        }
        *address_ptr = address;
        *cap = capacity;
    }
    return read_close(file, path, (void *)*address_ptr, file_size);
}

extern "C" uint32_t mhfu_xram_peek(const char *path, void *dst, uint32_t length)
{
    uint32_t file_size;
    SceUID file = open_sized(path, &file_size);
    if (file < 0) return 0;
    return read_close(file, path, dst, length < file_size ? length : file_size);
}

/* Volatile is released at every quest exit, which would drop the block under its user. */
extern "C" uint32_t mhfu_xram_stage_file(const char *path, uint32_t *size)
{
    if (!mhfu_xram_mode) mhfu_xram_init();
    if (mhfu_xram_mode != XRAM_RAW) {
        mhfu_log("[xram] %s not staged: only the raw window keeps a file", path);
        return 0;
    }
    uint32_t address = 0, cap = 0;
    *size = mhfu_xram_read(path, &address, &cap);
    return *size ? address : 0;
}

/* Partition 2 low, as the framework's other blocks: high lands in the extra-RAM window. */
extern "C" uint32_t mhfu_xram_stage_part(const char *path, uint32_t budget, uint32_t *size,
                                         uint32_t *taken)
{
    uint32_t file_size;
    SceUID file = open_sized(path, &file_size);
    if (file < 0) return 0;
    const uint32_t bytes = (file_size + 64u + 0xFFu) & ~0xFFu;
    if (file_size > budget || bytes > budget) {
        sceIoClose(file);
        mhfu_log("[xram] %s not staged: %uB past the %uB of partition left", path, (unsigned)file_size,
                 (unsigned)budget);
        return 0;
    }
    SceUID block = sceKernelAllocPartitionMemory(2, "mhfu_stage", PSP_SMEM_Low, bytes, 0);
    if (block < 0) {
        sceIoClose(file);
        mhfu_log("[xram] %s not staged: partition alloc of %uB failed rc=0x%08X", path,
                 (unsigned)bytes, (unsigned)block);
        return 0;
    }
    const uint32_t head = (uint32_t)(uintptr_t)sceKernelGetBlockHeadAddr(block);
    const uint32_t address = (head + 63u) & ~63u;
    if (head >= MHFU_USER_RAM_END) {
        sceIoClose(file);
        sceKernelFreePartitionMemory(block);
        mhfu_log("[xram] %s not staged: block 0x%08X is in the extra-RAM window", path,
                 (unsigned)head);
        return 0;
    }
    if (!read_close(file, path, (void *)(uintptr_t)address, file_size)) {
        sceKernelFreePartitionMemory(block);
        return 0;
    }
    *size = file_size;
    *taken = bytes;
    return address;
}

/* Quest exit: unlock our volatile so the reward save does not freeze. The entries
 * staged in it are dropped and staged again next quest. */
extern "C" void mhfu_xram_release(void)
{
    if (mhfu_xram_mode != XRAM_VOLATILE || g_vol_locked <= 0) return;
    for (int slot = 0; slot < MHFU_INJECT_MAX; slot++) {
        inject_entry_t *entry = &mhfu_inject_tab[slot];
        if (entry->used && entry->relocate) mhfu_inject_relocate_drop(entry);
    }
    g_vol_base = g_vol_size = g_vol_bump = 0;
    sceKernelVolatileMemUnlock(0);
    g_vol_locked = 0;
    mhfu_xram_log("[xram] VOLATILE released (quest exit) -> save-safe; re-stage next quest");
    mhfu_log("[inject] volatile released on quest exit (save-safe)");
}
