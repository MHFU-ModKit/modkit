/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu_framework.prx entry: module_start spawns the framework thread, which brings up the
 * hook manager, poll threads, mods and the quest-event anchors. */
#include <pspkernel.h>
#include <pspsdk.h>
#include <pspthreadman.h>
#include <pspsysmem.h>

#include "mhfu/log.h"
#include "mhfu/module.h"
#include "internal.h"
#include "xram.h"
#include "addresses.gen.h"
#include "modules.gen.inc"   /* k_mhfu_modules */

#define MOD_NAME mhfu_framework   /* a bare token: C++'s PSP_MODULE_INFO stringifies its name */
#define TEXT_OF(token) #token
#define NAME_TEXT(token) TEXT_OF(token)
#define MODULE_INFO(name, ...) PSP_MODULE_INFO(name, __VA_ARGS__)   /* expands MOD_NAME first */

/* Linker bounds of this module's loaded image: load base and first byte past .bss. */
extern "C" char _ftext[];
extern "C" char _end[];

/* Linker bounds of the carried modules' inits (mhfu/module.h). */
extern "C" const mhfu_module_init_fn __start_mhfu_module_inits[];
extern "C" const mhfu_module_init_fn __stop_mhfu_module_inits[];

/* PPSSPP's plugin loader leaves our image marked free, so the engine's big-monster construction
 * thread can get a stack inside the PRX and overwrite it; reserve our own range first. */
static void reserve_self_memory(void)
{
    uint32_t base = ((uint32_t)(uintptr_t)_ftext) & ~0xFFFu;          /* page down */
    uint32_t end  = (((uint32_t)(uintptr_t)_end) + 0xFFFu) & ~0xFFFu; /* page up   */
    uint32_t size = end - base;
    SceUID guard = sceKernelAllocPartitionMemory(
        PSP_MEMORY_PARTITION_USER, "mhfu_self_guard", PSP_SMEM_Addr, size, (void *)base);
    if (guard >= 0) {
        void *got = sceKernelGetBlockHeadAddr(guard);
        mhfu_log("[framework] self-guard reserved [0x%08X,0x%08X) %uKB blk=0x%X got=0x%08X",
                 (unsigned)base, (unsigned)end, (unsigned)(size / 1024), (unsigned)guard,
                 (unsigned)(uintptr_t)got);
    } else {
        mhfu_log("[framework] self-guard FAILED rc=0x%08X for [0x%08X,0x%08X) — narrow fallback",
                 (unsigned)guard, (unsigned)base, (unsigned)end);
        /* fallback: reserve only the zone where that stack meets our import stubs */
        SceUID narrow_block = sceKernelAllocPartitionMemory(
            PSP_MEMORY_PARTITION_USER, "mhfu_zone_guard", PSP_SMEM_Addr,
            0x4000, (void *)MHFU_PRX_STACK_GUARD);
        mhfu_log("[framework] narrow self-guard [0x%08X,+0x4000) rc/blk=0x%X",
                 (unsigned)MHFU_PRX_STACK_GUARD, (unsigned)narrow_block);
    }
}

/* The studio's collision push writes STAGE_SCRATCH through the debugger; keep our own blocks
 * (the Lua slab first) out of it. Emulator only: nothing writes it on a PSP, where RAM is short. */
static void reserve_stage_scratch(void)
{
    if (mhfu_xram_mode != XRAM_RAW) return;
    SceUID block = sceKernelAllocPartitionMemory(
        PSP_MEMORY_PARTITION_USER, "mhfu_stage_scratch", PSP_SMEM_Addr,
        MHFU_STAGE_SCRATCH_COUNT, (void *)MHFU_STAGE_SCRATCH);
    mhfu_log("[framework] stage scratch [0x%08X,+%uKB) %s rc/blk=0x%X",
             (unsigned)MHFU_STAGE_SCRATCH, (unsigned)(MHFU_STAGE_SCRATCH_COUNT / 1024),
             block >= 0 ? "reserved" : "NOT reserved", (unsigned)block);
}

/* The framework and the modules it carries, with the versions this image was built from. */
static void log_modules(void)
{
    for (const auto &module : k_mhfu_modules)
        mhfu_log("[framework] module %s %s", module.id, module.version);
}

MODULE_INFO(MOD_NAME, 0, 1, 1);
PSP_MAIN_THREAD_ATTR(0);
/* newlib takes its whole heap at the first malloc. Only its number formatting asks for some (4 KB
 * at most); Lua has its slab, and what needs more takes a partition block. */
PSP_HEAP_SIZE_KB(16);

static void start_thread(const char *name, int (*entry)(SceSize, void *))
{
    SceUID thread = sceKernelCreateThread(name, (SceKernelThreadEntry)entry,
                                      0x18, 0x1000, 0, NULL);
    if (thread >= 0) {
        sceKernelStartThread(thread, 0, NULL);
        mhfu_log("[framework] thread '%s' started (uid=0x%08lx)",
                 name, (unsigned long)thread);
    } else {
        mhfu_log("[framework] thread '%s' create failed: %d", name, thread);
    }
}

/* The boot sequence, on its own thread. No crt0 main or heap setup runs at load: in MHFU's
 * full partition it fails with 0x800200D9 before any log. */
static int framework_main(SceSize args, void *argp)
{
    (void)args; (void)argp;
    mhfu_log("[framework] %s starting", NAME_TEXT(MOD_NAME));

    /* first, before the game can place a thread stack inside our image */
    reserve_self_memory();
    log_modules();

    /* before any model registers */
    mhfu_xram_init();
    /* before any mod allocates (the Lua slab would land on it) */
    reserve_stage_scratch();
    mhfu_hook_init();
    for (const mhfu_module_init_fn *init = __start_mhfu_module_inits;
         init < __stop_mhfu_module_inits; init++)
        (*init)();
    mhfu_joint_fix_init();

    start_thread("mhfu_spawn_poll", mhfu_event_spawn_poll_thread);
    start_thread("mhfu_deferred", mhfu_hook_deferred_thread);

    /* each mod registers its events and hooks and starts its threads in init() */
    mhfu_mod_init_all();

    mhfu_log("[framework] ready, user partition free: max=%u total=%u",
             (unsigned)sceKernelMaxFreeMemSize(), (unsigned)sceKernelTotalFreeMemSize());

    /* installs the quest-event anchors, then watches them for good */
    mhfu_event_install_thread(0, NULL);

    for (;;) sceKernelDelayThread(1000 * 1000);
    return 0;
}

/* Runs on the kernel loader thread (tiny stack, FPU off): no I/O here. Spawn the framework
 * thread, whose stack also runs the mods' scripts at boot, and return at once. */
extern "C" int module_start(SceSize args, void *argp)
{
    SceUID thread = sceKernelCreateThread("mhfu_framework", framework_main, 0x18,
                                      MHFU_LUA_STACK, THREAD_ATTR_USER, NULL);
    if (thread >= 0) {
        sceKernelStartThread(thread, args, argp);
        return 0;
    }
    return thread;
}

/* newlib references _exit; the framework never exits. */
extern "C" void _exit(int status) { (void)status; for (;;) sceKernelDelayThread(1000000); }

extern "C" int module_stop(SceSize args, void *argp)
{
    (void)args; (void)argp;
    mhfu_mod_shutdown_all();
    mhfu_hook_release_all();   /* the anchors, detours and core patches too */
    mhfu_log_close();
    return 0;
}
