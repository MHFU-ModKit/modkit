/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Runs a script on a thread with a small stack, as lua_host's threads do. */
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#include "../mods/lua_host/stack.h"
#include "lauxlib.h"   /* Lua is built as C++ here too */
#include "lualib.h"

#define UNUSED_BYTE 0xFF   /* what the PSP fills a new stack with */

static struct { const char *source; char answer[256]; char *base; size_t size; int limited; } g_run;

static void *heap(void *, void *block, size_t, size_t size)
{
    if (size) return realloc(block, size);
    free(block);
    return nullptr;
}

static void *run(void *)
{
    lua_State *L = lua_newstate(heap, nullptr);
    luaL_requiref(L, "_G", luaopen_base, 1);
    luaL_requiref(L, "string", luaopen_string, 1);
    luaL_requiref(L, "table", luaopen_table, 1);
    lua_settop(L, 0);
    mhfu_lua_stack_floor(g_run.limited ? (uintptr_t)g_run.base : 0);
    if (luaL_loadstring(L, g_run.source) == LUA_OK) lua_pcall(L, 0, 1, 0);
    strncpy(g_run.answer, luaL_tolstring(L, -1, nullptr), sizeof(g_run.answer) - 1);
    lua_close(L);
    return nullptr;
}

/* What source returns or fails with; *untouched is how much of the stack it never reached. */
extern "C" const char *host_run(const char *source, size_t size, int limited, size_t *untouched)
{
    void *block = nullptr;
    if (posix_memalign(&block, 0x4000, size)) return nullptr;
    memset(block, UNUSED_BYTE, size);
    memset(g_run.answer, 0, sizeof(g_run.answer));
    g_run.source = source; g_run.base = (char *)block; g_run.size = size; g_run.limited = limited;
    pthread_attr_t attributes;
    pthread_attr_init(&attributes);
    pthread_t thread;
    if (pthread_attr_setstack(&attributes, block, size) || pthread_create(&thread, &attributes, run, nullptr))
        return nullptr;
    pthread_join(thread, nullptr);
    *untouched = 0;
    while (*untouched < size && ((unsigned char *)block)[*untouched] == UNUSED_BYTE) ++*untouched;
    free(block);
    return g_run.answer;
}
