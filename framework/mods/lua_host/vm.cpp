/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The Lua VM: its slab allocator, the lock every entry takes and the panic handler. */
#include <pspthreadman.h>
#include <pspsysmem.h>

#include "internal.h"
#include "mhfu/log.h"
#include "lua_host.h"
#include "stack.h"
#include "tlsf.h"

/* ------------------------------------------------------------------ slab
 * TLSF (third_party/tlsf) over one fixed slab, so Lua never competes with the game for heap.
 *
 * The size is a band: a smaller slab fails to compile a mod at boot, a bigger one takes what the
 * game loads a section's assets into, and without that it exits. Size it off the live and peak
 * that `VM ready` logs, and the partition's rest off `[framework] ready`. */
#define LUA_SLAB_BYTES (448 * 1024)

static tlsf_t    g_tlsf;
static SceUID    g_slab_uid = -1;
/* bytes in Lua's blocks, kept in the status block for a debugger */
static volatile uint32_t &g_live = mhfu_status_block[MHFU_FW_STATUS_SLAB_USED / 4];
unsigned         mhfu_lua_slab_peak;

unsigned mhfu_lua_slab_live(void) { return g_live; }

static void note_largest(void *ptr, size_t size, int used, void *user)
{
    (void)ptr;
    unsigned *largest = (unsigned *)user;
    if (!used && size > *largest) *largest = (unsigned)size;
}

unsigned mhfu_lua_slab_largest(void)
{
    unsigned largest = 0;
    if (g_tlsf) tlsf_walk_pool(tlsf_get_pool(g_tlsf), note_largest, &largest);
    return largest;
}

static void *lua_slab_alloc(void *user_data, void *old_block, size_t old_size, size_t new_size)
{
    (void)user_data; (void)old_size;
    if (old_block) g_live -= (unsigned)tlsf_block_size(old_block);
    if (new_size == 0) { tlsf_free(g_tlsf, old_block); return 0; }
    void *block = tlsf_realloc(g_tlsf, old_block, new_size);
    if (block || old_block)    /* a failed grow keeps old_block */
        g_live += (unsigned)tlsf_block_size(block ? block : old_block);
    if (g_live > mhfu_lua_slab_peak) mhfu_lua_slab_peak = g_live;
    return block;
}

/* ------------------------------------------------------------------ VM */

lua_State           *mhfu_lua_vm;
volatile int         mhfu_lua_have_tick;
static volatile int  g_paniced;     /* set by panic handler          */
volatile int         mhfu_lua_ready;
static SceUID        g_lua_sema = -1;
static volatile int  g_holder = -1;   /* the thread inside the VM */

static void note_stack(void)
{
    mhfu_lua_stack_floor((uintptr_t)__builtin_frame_address(0) - (uintptr_t)sceKernelCheckThreadStack());
}

/* The VM is not reentrant: the exec, poll and worker threads all take this lock. */
int mhfu_lua_enter(void)
{
    if (!mhfu_lua_vm || g_paniced || !mhfu_lua_ready) return 0;
    sceKernelWaitSema(g_lua_sema, 1, 0);
    if (g_paniced) { sceKernelSignalSema(g_lua_sema, 1); return 0; }
    g_holder = sceKernelGetThreadId();
    note_stack();
    return 1;
}
void mhfu_lua_leave(void)
{
    g_holder = -1;
    sceKernelSignalSema(g_lua_sema, 1);
}

int mhfu_lua_vm_held(void) { return g_holder >= 0 && g_holder == sceKernelGetThreadId(); }

/* Lua's default panic aborts, which exits the game: release the lock and answer a blocked
 * game thread so no waiter hangs, then park this thread. */
static int lua_host_panic(lua_State *L)
{
    const char *message = lua_type(L, -1) == LUA_TSTRING ? lua_tostring(L, -1) : 0;
    mhfu_log("[lua_host] PANIC (VM disabled, game kept alive): %s",
             message ? message : "?");
    g_paniced = 1;
    g_holder = -1;
    mhfu_lua_exec_panic();
    if (g_lua_sema >= 0) sceKernelSignalSema(g_lua_sema, 1);
    for (;;) sceKernelDelayThread(1000 * 1000);
    return 0; /* unreachable */
}

int mhfu_lua_vm_init(void)
{
    g_lua_sema = sceKernelCreateSema("mhfu_lua_lock", 0, 1, 1, 0);
    if (g_lua_sema < 0) { mhfu_log("[lua_host] CreateSema FAILED rc=0x%08X", g_lua_sema); return -1; }

    g_slab_uid = sceKernelAllocPartitionMemory(
        2 /* PSP_MEMORY_PARTITION_USER */, "mhfu_lua_slab",
        PSP_SMEM_Low, LUA_SLAB_BYTES + 64, 0);
    if (g_slab_uid < 0) {
        mhfu_log("[lua_host] AllocPartitionMemory FAILED rc=0x%08X", g_slab_uid);
        return -1;
    }
    mhfu_log("[lua_host] free mem after %uKB slab: max=%u total=%u",
             (unsigned)(LUA_SLAB_BYTES / 1024),
             (unsigned)sceKernelMaxFreeMemSize(),
             (unsigned)sceKernelTotalFreeMemSize());
    void *base = sceKernelGetBlockHeadAddr(g_slab_uid);
    g_tlsf = tlsf_create_with_pool((void *)(((unsigned)base + 7u) & ~7u), LUA_SLAB_BYTES);
    if (!g_tlsf) { mhfu_log("[lua_host] tlsf_create_with_pool FAILED"); return -1; }
    return 0;
}

int mhfu_lua_vm_open(void)
{
    mhfu_lua_vm = lua_newstate(lua_slab_alloc, 0);
    if (!mhfu_lua_vm) { mhfu_log("[lua_host] lua_newstate FAILED (slab OOM?)"); return -1; }
    lua_atpanic(mhfu_lua_vm, lua_host_panic);
    note_stack();   /* setup runs scripts before anything can enter */
    return 0;
}

void mhfu_lua_vm_close(void)
{
    if (mhfu_lua_vm) { lua_close(mhfu_lua_vm); mhfu_lua_vm = 0; }
    g_tlsf = 0;
    if (g_slab_uid >= 0) { sceKernelFreePartitionMemory(g_slab_uid); g_slab_uid = -1; }
    if (g_lua_sema >= 0) { sceKernelDeleteSema(g_lua_sema); g_lua_sema = -1; }
}
