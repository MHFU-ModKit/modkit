/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Mods are .lua files in LUA_MODS_DIR: run at boot, re-run when one changes. Libraries are
 * .lua files in its lib/ subdirectory, run only through require and re-run in place when one
 * that has been required changes. */
#include <pspiofilemgr.h>
#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "host.gen.h"
#include "mhfu/log.h"
#include "mhfu/world.h"
#include "lua_host.h"
#include "internal.h"

#define LUA_MODS_DIR MHFU_HOST_MODS_DIR
#define LIB_PREFIX   "lib/"
/* Hot reload tracks MAX_TRACKED scripts and libraries with names (lib/ included) under NAME_CAP
 * bytes; any other script never runs, since an untracked one would re-run on every scan. */
#define MAX_TRACKED 16
#define NAME_CAP    MHFU_HOST_NAME_CAP

typedef char script_path_t[sizeof(LUA_MODS_DIR) + NAME_CAP];

static void script_path(script_path_t &out, const char *name)
{
    snprintf(out, sizeof(out), "%s/%.*s", LUA_MODS_DIR, NAME_CAP - 1, name);
}

static int ends_with_lua(const char *text)
{
    int length = (int)strlen(text);
    if (length < 5) return 0;                 /* need at least "x.lua" */
    if (text[0] == '_') return 0;           /* '_'-prefixed = private partial (e.g. _prelude) */
    return text[length-4] == '.'
        && (text[length-3]|0x20) == 'l'
        && (text[length-2]|0x20) == 'u'
        && (text[length-1]|0x20) == 'a';
}

/* Scripts compile straight from the file through this buffer, so no whole script is held in
 * memory (the slab has that room, vm.cpp). The VM lock serialises every compile. */
static char g_read_buffer[2048];

typedef struct { SceUID file; int total; int err; } reader_t;

static const char *read_chunk(lua_State *L, void *user_data, size_t *size)
{
    (void)L;
    reader_t *reader = (reader_t *)user_data;
    int bytes_read = sceIoRead(reader->file, g_read_buffer, sizeof(g_read_buffer));
    if (bytes_read < 0) reader->err = bytes_read;
    if (bytes_read <= 0) { *size = 0; return 0; }
    reader->total += bytes_read;
    *size = (size_t)bytes_read;
    return g_read_buffer;
}

/* Compile one script (a basename, or lib/<name>.lua), leaving its chunk on the stack; its size,
 * or -1 on failure (logged). */
static int compile_script(lua_State *L, const char *name)
{
    script_path_t path;
    script_path(path, name);
    reader_t reader = { sceIoOpen(path, PSP_O_RDONLY, 0), 0, 0 };
    if (reader.file < 0) { mhfu_log("[lua_host] open FAILED %s rc=0x%08X", path, (unsigned)reader.file); return -1; }
    char chunk[NAME_CAP + 1];
    snprintf(chunk, sizeof(chunk), "@%.*s", NAME_CAP - 1, name);   /* '@': a file name */
    int load_status = lua_load(L, read_chunk, &reader, chunk, 0);
    sceIoClose(reader.file);
    if (reader.err < 0) {
        mhfu_log("[lua_host] read FAILED %s rc=0x%08X", name, (unsigned)reader.err);
        lua_pop(L, 1);
        return -1;
    }
    if (load_status != LUA_OK) {
        mhfu_log("[lua_host] compile FAILED %s: %s (largest free block %uB)",
                 name, lua_tostring(L, -1), mhfu_lua_slab_largest());
        lua_pop(L, 1);
        return -1;
    }
    return reader.total;
}

/* What the VM holds once a script has run, for the log. */
static unsigned live_after(lua_State *L)
{
    lua_gc(L, LUA_GCCOLLECT, 0);
    return mhfu_lua_slab_live();
}

/* Read, compile and run one mod by basename. The caller holds the VM (setup
 * is single-threaded; hot reload takes the lock). 0 ok / -1 err. */
static int load_lua_file(lua_State *L, const char *name)
{
    int size = compile_script(L, name);
    if (size < 0) return -1;
    if (lua_pcall(L, 0, 0, 0) != LUA_OK) {
        mhfu_log("[lua_host] run FAILED %s: %s", name, lua_tostring(L, -1));
        lua_pop(L, 1);
        return -1;
    }
    mhfu_log("[lua_host] loaded mod %s (%dB), live=%uB", name, size, live_after(L));
    return 0;
}

/* ------------------------------------------------------------ hot reload
 * A script whose (size, mtime) changed is re-run in the same VM: its
 * mhfu.on_*(fn) calls replace the stored handlers, so the installed hooks call
 * the new closures with no reinstall. One shared global env: a script's module
 * locals reset on reload, two scripts on one event means the last wins, and a
 * deleted script's handlers stay registered. A library re-runs with
 * package.loaded[name] still set, so one that keeps state can reuse its table. */
typedef struct {
    char           name[NAME_CAP];
    SceOff         size;
    ScePspDateTime mtime;
} tracked_t;
static tracked_t g_tracked[MAX_TRACKED];
static int       g_tracked_count;
static int       g_refusal_logged;
static int       g_boot_load;             /* the boot load reads ms0 before gameplay */

static int find_tracked(const char *name)
{
    for (int slot = 0; slot < g_tracked_count; slot++)
        if (strcmp(g_tracked[slot].name, name) == 0) return slot;
    return -1;
}

/* name's slot, added when new; -1 past the cap or for a name that does not fit. */
static int track_slot(const char *name)
{
    int slot = find_tracked(name);
    if (slot >= 0) return slot;
    if (g_tracked_count >= MAX_TRACKED || strlen(name) >= NAME_CAP) return -1;
    snprintf(g_tracked[g_tracked_count].name, NAME_CAP, "%s", name);
    return g_tracked_count++;
}

static void log_refusal(const char *name)
{
    mhfu_log("[lua_host] %s not run: at most %d scripts, names under %d characters",
             name, MAX_TRACKED, NAME_CAP);
    g_refusal_logged = 1;
}

/* Records the file's (size, mtime): -1 no file, 1 it differs from the recorded one, else 0. */
static int restat(tracked_t *tracked)
{
    script_path_t path;
    script_path(path, tracked->name);
    SceIoStat file_stat;
    memset(&file_stat, 0, sizeof(file_stat));
    if (sceIoGetstat(path, &file_stat) < 0) return -1;
    int changed = tracked->size != file_stat.st_size
        || memcmp(&tracked->mtime, &file_stat.sce_st_mtime, sizeof(ScePspDateTime)) != 0;
    tracked->size  = file_stat.st_size;
    tracked->mtime = file_stat.sce_st_mtime;
    return changed;
}

/* require's loader for a library: its chunk, then the log line a mod gets. */
static int run_library(lua_State *L)
{
    lua_pushvalue(L, lua_upvalueindex(1));
    lua_insert(L, 1);
    lua_call(L, lua_gettop(L) - 1, 1);
    mhfu_log("[lua_host] loaded %s (%dB), live=%uB", lua_tostring(L, lua_upvalueindex(3)),
             (int)lua_tointeger(L, lua_upvalueindex(2)), live_after(L));
    return 1;
}

/* ------------------------------------------------------------ require
 * package.searchers is {preload, lib_searcher}: require("name") runs mods/lib/name.lua once
 * and caches what it returns in package.loaded. Outside the boot load a library is read only
 * in gameplay, so a mod requires its libraries at its top level. */
static int lib_searcher(lua_State *L)
{
    const char *mod = luaL_checkstring(L, 1);
    for (const char *letter = mod; *letter; letter++)
        if (!isalnum((unsigned char)*letter) && *letter != '_') {
            lua_pushfstring(L, "no library '%s': names are letters, digits and _", mod);
            return 1;
        }
    char name[NAME_CAP];
    if (!*mod || snprintf(name, sizeof(name), LIB_PREFIX "%s.lua", mod) >= (int)sizeof(name)) {
        lua_pushfstring(L, "no library '%s': the name is empty or too long", mod);
        return 1;
    }
    if (!g_boot_load && !mhfu_world_ms0_io_safe()) {
        lua_pushfstring(L, "mods/%s not read: no Memory Stick access now, require it at a "
                           "mod's top level", name);
        return 1;
    }
    script_path_t path;
    script_path(path, name);
    SceIoStat file_stat;
    memset(&file_stat, 0, sizeof(file_stat));
    if (sceIoGetstat(path, &file_stat) < 0) {
        lua_pushfstring(L, "no file 'mods/%s'", name);
        return 1;
    }
    int slot = track_slot(name);
    if (slot < 0) {
        log_refusal(name);
        return luaL_error(L, "mods/%s not loaded: hot reload tracks at most %d files",
                          name, MAX_TRACKED);
    }
    restat(&g_tracked[slot]);
    int size = compile_script(L, name);
    if (size < 0) return luaL_error(L, "mods/%s did not load (framework.log has why)", name);
    lua_pushinteger(L, size);
    lua_pushstring(L, name);
    lua_pushcclosure(L, run_library, 3);
    lua_pushstring(L, path);
    return 2;
}

void mhfu_lua_install_require(lua_State *L)
{
    luaL_requiref(L, LUA_LOADLIBNAME, luaopen_package, 1);   /* package and require */
    lua_getfield(L, -1, "searchers");
    lua_pushcfunction(L, lib_searcher); lua_rawseti(L, -2, 2);
    lua_pushnil(L); lua_rawseti(L, -2, 4);
    lua_pushnil(L); lua_rawseti(L, -2, 3);
    lua_pop(L, 1);
    /* the rest of package reads files or loads C */
    static const char *const drop[] = { MHFU_HOST_PACKAGE_REMOVED, 0 };
    for (int position = 0; drop[position]; position++) { lua_pushnil(L); lua_setfield(L, -2, drop[position]); }
    lua_pop(L, 1);
}

/* Re-runs a required library in place; 0 ok, 1 not required yet, -1 failed (logged). */
static int rerun_library(lua_State *L, const char *name)
{
    char mod[NAME_CAP];
    snprintf(mod, sizeof(mod), "%s", name + sizeof(LIB_PREFIX) - 1);
    mod[strlen(mod) - 4] = 0;                               /* ".lua" */
    luaL_getsubtable(L, LUA_REGISTRYINDEX, LUA_LOADED_TABLE);
    int required = lua_getfield(L, -1, mod) != LUA_TNIL;
    lua_pop(L, 1);
    if (!required) { lua_pop(L, 1); return 1; }
    if (compile_script(L, name) < 0) { lua_pop(L, 1); return -1; }
    script_path_t path;
    script_path(path, name);
    lua_pushstring(L, mod);
    lua_pushstring(L, path);
    if (lua_pcall(L, 2, 1, 0) != LUA_OK) {
        mhfu_log("[lua_host] run FAILED %s: %s", name, lua_tostring(L, -1));
        lua_pop(L, 2);
        return -1;
    }
    if (lua_isnil(L, -1)) lua_pop(L, 1);
    else lua_setfield(L, -2, mod);
    lua_pop(L, 1);
    return 0;
}

int mhfu_lua_load_dir(lua_State *L)
{
    SceUID dir = sceIoDopen(LUA_MODS_DIR);
    if (dir < 0) {
        mhfu_log("[lua_host] mods dir absent (%s) rc=0x%08X", LUA_MODS_DIR, (unsigned)dir);
        return 0;
    }
    g_boot_load = 1;
    int loaded = 0;
    SceIoDirent dir_entry;
    for (;;) {
        memset(&dir_entry, 0, sizeof(dir_entry));
        int read_status = sceIoDread(dir, &dir_entry);
        if (read_status <= 0) break;                              /* end of dir / error */
        if (FIO_S_ISDIR(dir_entry.d_stat.st_mode)) continue;  /* skip subdirs, lib/ among them */
        if (!ends_with_lua(dir_entry.d_name)) continue;
        if (track_slot(dir_entry.d_name) < 0) { log_refusal(dir_entry.d_name); continue; }
        if (load_lua_file(L, dir_entry.d_name) == 0) loaded++;
    }
    g_boot_load = 0;
    sceIoDclose(dir);
    return loaded;
}

/* After the boot load, so the first poll does not see every file as changed. */
void mhfu_lua_prime_tracked(void)
{
    for (int slot = 0; slot < g_tracked_count; slot++) restat(&g_tracked[slot]);
}

/* The VM is held: the tick may have changed hands, and the old closures are garbage. */
static void after_reload(lua_State *L)
{
    lua_getglobal(L, "mhfu_tick");
    mhfu_lua_have_tick = lua_isfunction(L, -1);
    lua_pop(L, 1);
    lua_gc(L, LUA_GCCOLLECT, 0);
}

/* Counts one hot reload, and settles the VM after one that ran; 1 when it ran. */
static int reload_done(int ran)
{
    mhfu_status_add(ran ? MHFU_FW_STATUS_RELOADS : MHFU_FW_STATUS_RELOAD_FAILS);
    if (ran) after_reload(mhfu_lua_vm);
    return ran;
}

/* Worker thread. The stat is recorded before the reload, so a script that fails
 * to compile is not retried every poll. A new script is loaded while there is room. */
void mhfu_lua_hot_reload_scan(void)
{
    /* Memory Stick I/O while the savedata utility loads or saves freezes the PSP. */
    if (!mhfu_world_ms0_io_safe()) return;
    SceUID dir = sceIoDopen(LUA_MODS_DIR);
    if (dir < 0) return;
    int reloaded = 0;
    SceIoDirent dir_entry;
    for (;;) {
        memset(&dir_entry, 0, sizeof(dir_entry));
        if (sceIoDread(dir, &dir_entry) <= 0) break;
        if (FIO_S_ISDIR(dir_entry.d_stat.st_mode)) continue;
        if (!ends_with_lua(dir_entry.d_name)) continue;

        int slot = find_tracked(dir_entry.d_name);
        int fresh = slot < 0;
        if (fresh && (slot = track_slot(dir_entry.d_name)) < 0) {
            if (!g_refusal_logged) log_refusal(dir_entry.d_name);
            continue;
        }
        int changed = restat(&g_tracked[slot]);   /* recorded first (no retry spin) */
        if (changed < 0 || (!fresh && !changed)) continue;

        if (!mhfu_lua_enter()) break;          /* VM busy/dead — try later */
        mhfu_log("[lua_host] hot-reload %s ...", dir_entry.d_name);
        reloaded += reload_done(load_lua_file(mhfu_lua_vm, dir_entry.d_name) == 0);
        mhfu_lua_leave();
    }
    sceIoDclose(dir);

    for (int slot = 0; slot < g_tracked_count; slot++) {
        tracked_t *tracked = &g_tracked[slot];
        if (strncmp(tracked->name, LIB_PREFIX, sizeof(LIB_PREFIX) - 1) != 0) continue;
        if (restat(tracked) != 1) continue;
        if (!mhfu_lua_enter()) break;
        mhfu_log("[lua_host] hot-reload %s ...", tracked->name);
        reloaded += reload_done(rerun_library(mhfu_lua_vm, tracked->name) == 0);
        mhfu_lua_leave();
    }
    if (reloaded)
        mhfu_log("[lua_host] hot-reloaded %d script(s), live=%uB",
                 reloaded, mhfu_lua_slab_live());
}
