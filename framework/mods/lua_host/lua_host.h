/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* lua_host's shared state between its files; not part of the SDK. */
#ifndef MHFU_LUA_HOST_H
#define MHFU_LUA_HOST_H

#include <stdint.h>

extern "C" {
#include "lua.h"
#include "lualib.h"
#include "lauxlib.h"
}

#include "marshal.h"

/* The mod id, and the owner of every event lua_host registers. */
#define MHFU_LUA_HOST_ID "lua_host"

/* --- the VM (vm.cpp) --- */
extern lua_State   *mhfu_lua_vm;
extern volatile int mhfu_lua_have_tick;   /* a global mhfu_tick is defined */
extern volatile int mhfu_lua_ready;       /* setup done: events may enter the VM */
extern unsigned     mhfu_lua_slab_peak;   /* high-water mark, for the log */

int      mhfu_lua_vm_init(void);          /* the lock and the slab; -1 on failure */
int      mhfu_lua_vm_open(void);          /* the state on the slab; -1 on failure */
void     mhfu_lua_vm_close(void);
unsigned mhfu_lua_slab_live(void);
unsigned mhfu_lua_slab_largest(void);    /* the largest free block: what one allocation can get */
/* Every entry into the VM sits between these, on a thread with MHFU_LUA_STACK; 0 = VM down. */
int      mhfu_lua_enter(void);
void     mhfu_lua_leave(void);

/* --- the event bridge (events.cpp); the exec thread in marshal.h --- */
/* Runs one marshalled request's Lua; the exec thread's server. */
void mhfu_lua_serve(mhfu_lua_req_t *request);
/* Runs an event's handler on the exec thread, whatever thread the event comes on; returns the
 * number it answers, or input. */
uint32_t mhfu_lua_fire(const char *event, const int *handler, mhfu_lua_push_fn push,
                       const void *context, uint32_t input);
/* Sets the integer field name of the table at the top of the stack. */
void mhfu_lua_set_int(lua_State *L, const char *name, lua_Integer value);
/* table[key] or table[position], fallback where nil; another type raises. */
lua_Integer mhfu_lua_int(lua_State *L, int table, const char *key, lua_Integer fallback);
lua_Integer mhfu_lua_int_at(lua_State *L, int table, int position, lua_Integer fallback);
/* table[position], which has to be an integer. */
lua_Integer mhfu_lua_need_int_at(lua_State *L, int table, int position);
lua_Number mhfu_lua_number(lua_State *L, int table, const char *key, lua_Number fallback);
int mhfu_lua_flag(lua_State *L, int table, const char *key);
/* table[key]'s index in names, fallback where nil. */
int mhfu_lua_option(lua_State *L, int table, const char *key, const char *const *names,
                    int fallback);
/* Replaces *slot with a registry ref to the function at stack index 1. */
void mhfu_lua_store_ref(lua_State *L, int *slot);

/* Sets mhfu.addr on the table at the top of the stack (addr.cpp). */
void mhfu_lua_addr_install(lua_State *L);

/* --- memory-stick scripts (scripts.cpp) --- */
int  mhfu_lua_load_dir(lua_State *L);     /* runs every script; returns how many ran */
void mhfu_lua_prime_tracked(void);        /* records each script's stat for hot reload */
void mhfu_lua_hot_reload_scan(void);
void mhfu_lua_install_require(lua_State *L);  /* package, with only the mods/lib searcher */

/* --- the mhfu table: lb_<name> for each function a declaration file declares --- */
#include "lua_api.gen.h"

#endif /* MHFU_LUA_HOST_H */
