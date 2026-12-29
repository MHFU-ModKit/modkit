/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* lua_host: a sandboxed Lua 5.4 VM running mods from the memory stick against the
 * mhfu.* API. Setup, the 10 Hz worker and the mod descriptor. */
#include <pspctrl.h>
#include <pspthreadman.h>

#include "mhfu/inject.h"
#include "mhfu/log.h"
#include "mhfu/mod.h"
#include "mhfu/world.h"
#include "mhfu/brain.h"           /* the C constants the declarations name */
#include "mhfu/em_vhook.h"
#include "mhfu/ids.h"
#include "mhfu/npc.h"
#include "lua_host.h"
#include "internal.h"
#include "host.gen.h"
#include "lua_api.gen.inc"        /* k_mhfu_funcs, k_mhfu_consts, k_sandbox_libs, k_sandbox_removed */

/* embed.S: a NUL-terminated copy of lua/lib/_prelude.lua */
extern "C" const char mhfu_lua_prelude[];

static void register_mhfu_api(lua_State *L)
{
    lua_newtable(L);                       /* the mhfu table */
    luaL_setfuncs(L, k_mhfu_funcs, 0);
    for (int position = 0; k_mhfu_consts[position].name; position++) {
        lua_pushinteger(L, k_mhfu_consts[position].value);
        lua_setfield(L, -2, k_mhfu_consts[position].name);
    }
    mhfu_lua_addr_install(L);
    lua_setglobal(L, "mhfu");
}

static void remove_unsafe_globals(lua_State *L)
{
    for (int position = 0; k_sandbox_removed[position]; position++) {
        lua_pushnil(L);
        lua_setglobal(L, k_sandbox_removed[position]);
    }
}

/* Only lua/host.toml's libraries and a require limited to mods/lib are opened; io, os and
 * debug are not linked. */
static int lua_host_setup(void)
{
    if (mhfu_lua_vm_open() != 0) return -1;
    lua_State *L = mhfu_lua_vm;

    for (const luaL_Reg *lib = k_sandbox_libs; lib->name; lib++) {
        luaL_requiref(L, lib->name, lib->func, 1);
        lua_pop(L, 1);
    }
    mhfu_lua_install_require(L);
    remove_unsafe_globals(L);
    register_mhfu_api(L);

    /* the OO layer (mhfu.world, mhfu.entity, mhfu.mem) before any mod; the flat
     * API works without it */
    if (luaL_loadstring(L, mhfu_lua_prelude) == LUA_OK
        && lua_pcall(L, 0, 0, 0) == LUA_OK) {
        /* ok */
    } else {
        mhfu_log("[lua_host] prelude FAILED: %s", lua_tostring(L, -1));
        lua_pop(L, 1);
    }

    int loaded = mhfu_lua_load_dir(L);
    mhfu_log("[lua_host] %d mod(s) loaded", loaded);
    mhfu_lua_prime_tracked();

    lua_getglobal(L, "mhfu_tick");
    mhfu_lua_have_tick = lua_isfunction(L, -1);
    lua_pop(L, 1);

    mhfu_log("[lua_host] VM ready: api=%d lua_Number=%dB live=%uB peak=%uB largest free=%uB "
             "tick=%d", MHFU_LUA_API_VERSION, (int)sizeof(lua_Number), mhfu_lua_slab_live(),
             mhfu_lua_slab_peak, mhfu_lua_slab_largest(), mhfu_lua_have_tick);
    /* the scripts were just read from ms0, so a boot error need not wait for gameplay */
    mhfu_log_flush_held();
    return 0;
}

/* Worker passes the hunter has roamed the village for; menus and dialogue page breaks flick the
 * scene to free roam for a frame. */
#define ROAM_SETTLED MHFU_HOST_ROAM_SETTLED
static int g_roamed;

static void call_tick(void)
{
    if (!mhfu_lua_have_tick) return;
    /* mod ticks touch game memory: running one while the savedata utility loads
     * the save froze it, so only during gameplay */
    if ((!mhfu_world_ms0_io_safe() && g_roamed < ROAM_SETTLED) || !mhfu_lua_enter()) {
        mhfu_status_add(MHFU_FW_STATUS_TICK_SKIPS);
        return;
    }
    lua_getglobal(mhfu_lua_vm, "mhfu_tick");
    mhfu_status_add(MHFU_FW_STATUS_TICKS);
    if (lua_pcall(mhfu_lua_vm, 0, 0, 0) != LUA_OK) {
        mhfu_status_add(MHFU_FW_STATUS_TICK_ERRORS);
        mhfu_log("[lua_host] mhfu_tick error: %s", lua_tostring(mhfu_lua_vm, -1));
        lua_pop(mhfu_lua_vm, 1);
    }
    mhfu_lua_leave();
}

/* Injection at 10 Hz, to catch the raw model buffer before the overlay
 * transform reads it; held log lines, mhfu_tick and hot reload every fifth pass (2 Hz). */
static int worker(SceSize args, void *argp)
{
    (void)args; (void)argp;
    sceKernelDelayThread(3 * 1000 * 1000);   /* let game + framework settle */
    int sub = 0;
    for (;;) {
        sceKernelDelayThread(MHFU_HOST_PASS_MS * 1000);    /* 10 Hz base */
        mhfu_status_beat(MHFU_FW_THREAD_LUA_HOST);
        if (!mhfu_world_village_roam()) g_roamed = 0;
        else if (g_roamed < ROAM_SETTLED) g_roamed++;
        mhfu_inject_tick();
        if (++sub >= MHFU_HOST_TICK_PASSES) {
            sub = 0;
            if (mhfu_world_ms0_io_safe()) mhfu_log_flush_held();   /* lines held through a load */
            call_tick();
            mhfu_lua_hot_reload_scan();
        }
    }
    return 0;
}

static int lua_host_init(void)
{
    if (mhfu_lua_vm_init() != 0) return -1;

    if (lua_host_setup() != 0) return -1;

    /* Only now may the event trampolines enter the VM: setup may already have
     * installed framework hooks. */
    mhfu_lua_ready = 1;

    if (mhfu_lua_exec_start(mhfu_lua_serve) != 0) return -1;

    SceUID thread = sceKernelCreateThread("mhfu_lua_host",
                                      (SceKernelThreadEntry)worker,
                                      0x18, MHFU_LUA_STACK, 0, 0);
    if (thread < 0) { mhfu_log("[lua_host] CreateThread FAILED"); return -1; }
    sceKernelStartThread(thread, 0, 0);
    mhfu_log("[lua_host] init OK, exec + poll threads started");
    return 0;
}

static void lua_host_shutdown(void)
{
    mhfu_lua_ready = 0;
    mhfu_lua_exec_stop();
    mhfu_lua_vm_close();
    mhfu_lua_exec_free();
}

MHFU_MOD(.id = MHFU_LUA_HOST_ID, .version = "0.4",
         .needs = 0, .conflicts = 0,
         .init = lua_host_init, .shutdown = lua_host_shutdown);
