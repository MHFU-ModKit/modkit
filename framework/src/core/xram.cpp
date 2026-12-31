/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Files staged from the memory stick: PPSSPP's raw memory=64 window, or a partition block.
 */
#include "xram.h"
#include "mhfu/log.h"
#include "internal.h"
#include "addresses.gen.h"

#include <pspiofilemgr.h>
#include <pspsysmem.h>         /* sceKernelMaxFreeMemSize */

static uint32_t g_xram_bump = MHFU_INJECT_XRAM;   /* raw-window bump */
int             mhfu_xram_mode;

/* Write-probe a word. Faults on a real PSP, so call only behind the maxfree gate. */
static int xram_raw_probe(uint32_t addr)
{
    volatile uint32_t *probe_ptr = (volatile uint32_t *)addr;
    uint32_t save = *probe_ptr; *probe_ptr = 0xA5C30F04u;
    int ok = (*probe_ptr == 0xA5C30F04u); *probe_ptr = save;
    return ok;
}

/* More than 32 MB free happens only under PPSSPP memory=64, so the raw probe runs only there. */
extern "C" void mhfu_xram_init(void)
{
    if (mhfu_xram_mode) return;
    uint32_t maxfree = (uint32_t)sceKernelMaxFreeMemSize();
    if (maxfree > 0x02000000u && xram_raw_probe(MHFU_INJECT_XRAM)) {
        mhfu_xram_mode = XRAM_RAW;
        mhfu_log("[xram] raw window 0x%08X (emulator, %uMB free)",
                 MHFU_INJECT_XRAM, (unsigned)(maxfree / (1024 * 1024)));
    } else {
        mhfu_xram_mode = XRAM_NONE;
        mhfu_log("[xram] no extra RAM window");
    }
}

extern "C" int mhfu_xram_mapped(uint32_t address)
{
    mhfu_xram_init();
    return mhfu_xram_mode == XRAM_RAW && xram_raw_probe(address);
}

/* A 16-byte-aligned bump allocation from the window; 0 when exhausted or there is none. */
static uint32_t xram_alloc(uint32_t bytes)
{
    uint32_t address = (g_xram_bump + 15u) & ~15u;
    if (address + bytes > MHFU_EXTRA_RAM_END || !mhfu_xram_mapped(address)) return 0;
    g_xram_bump = address + bytes;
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

extern "C" uint32_t mhfu_xram_peek(const char *path, void *dst, uint32_t length)
{
    uint32_t file_size;
    SceUID file = open_sized(path, &file_size);
    if (file < 0) return 0;
    return read_close(file, path, dst, length < file_size ? length : file_size);
}

extern "C" int mhfu_xram_read_at(const char *path, uint32_t offset, void *dst, uint32_t length)
{
    SceUID file = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (file < 0) return 0;
    const int whole = sceIoLseek(file, offset, PSP_SEEK_SET) == (SceOff)offset
                      && sceIoRead(file, dst, length) == (int)length;
    sceIoClose(file);
    return whole;
}

extern "C" uint32_t mhfu_xram_stage_file(const char *path, uint32_t *size)
{
    mhfu_xram_init();
    if (mhfu_xram_mode != XRAM_RAW) {
        mhfu_log("[xram] %s not staged: only the raw window keeps a file", path);
        return 0;
    }
    uint32_t file_size;
    SceUID file = open_sized(path, &file_size);
    if (file < 0) return 0;
    const uint32_t capacity = (file_size + 0xFFFu) & ~0xFFFu;
    const uint32_t address = xram_alloc(capacity);
    if (!address) {
        sceIoClose(file);
        mhfu_log("[xram] exhausted (need %uKB)", (unsigned)(capacity / 1024));
        return 0;
    }
    *size = read_close(file, path, (void *)(uintptr_t)address, file_size);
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
