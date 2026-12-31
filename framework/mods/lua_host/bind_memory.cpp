/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.* log, raw memory and world-state bindings; declared in lua/meta/mhfu.d.lua. */
#include <pspsysmem.h>
#include <string.h>

#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "mhfu/types.h"
#include "mhfu/world.h"
#include "lua_host.h"
#include "addresses.gen.h"

int lb_log(lua_State *L) { mhfu_log("%s", luaL_checkstring(L, 1)); return 0; }
int lb_read_u8(lua_State *L) { lua_pushinteger(L, mhfu_mem_read_u8 ((uint32_t)luaL_checkinteger(L,1))); return 1; }
int lb_read_u16(lua_State *L) { lua_pushinteger(L, mhfu_mem_read_u16((uint32_t)luaL_checkinteger(L,1))); return 1; }
int lb_read_u32(lua_State *L) { lua_pushinteger(L, (lua_Integer)mhfu_mem_read_u32((uint32_t)luaL_checkinteger(L,1))); return 1; }
int lb_mem_valid(lua_State *L){ lua_pushboolean(L, mhfu_mem_valid((uint32_t)luaL_checkinteger(L,1))); return 1; }

/* Blocks of partition memory, kept until the game quits: the game may hold pointers into one after
 * the mod that asked is gone. */
#define RESERVED_MOST 4

typedef struct {
    char     name[24];
    uint32_t base;
    uint32_t size;
} reserved_t;
static reserved_t g_reserved[RESERVED_MOST];

static uint32_t reserve(const char *name, uint32_t size)
{
    /* Low: High lands in the extra RAM, which a real PSP lacks here. */
    SceUID block = sceKernelAllocPartitionMemory(2, name, PSP_SMEM_Low, size + 63, 0);
    if (block < 0) {
        mhfu_log("[lua_host] reserve %s: %u bytes FAILED rc=0x%08X", name, (unsigned)size, block);
        return 0;
    }
    uint32_t base = ((uint32_t)sceKernelGetBlockHeadAddr(block) + 63) & ~63u;
    for (uint32_t offset = 0; offset < size; offset += 4) mhfu_mem_write_u32(base + offset, 0);
    return base;
}

int lb_reserve(lua_State *L)
{
    size_t length = 0;
    const char *name = luaL_checklstring(L, 1, &length);
    const lua_Integer asked = luaL_checkinteger(L, 2);
    luaL_argcheck(L, length > 0 && length < sizeof(g_reserved[0].name), 1, "1 to 23 characters");
    luaL_argcheck(L, asked > 0 && asked <= MHFU_RESERVED_BYTES, 2, "too many bytes");
    const uint32_t size = ((uint32_t)asked + 3) & ~3u;
    for (reserved_t &held : g_reserved) {
        if (held.base && strcmp(held.name, name) != 0) continue;
        if (!held.base) {
            held.base = reserve(name, size);
            held.size = size;
            memcpy(held.name, name, length + 1);
        }
        if (!held.base || held.size < size) break;
        lua_pushinteger(L, (lua_Integer)held.base);
        return 1;
    }
    lua_pushnil(L);
    return 1;
}

int lb_write_u8(lua_State *L){ mhfu_mem_write_u8 ((uint32_t)luaL_checkinteger(L,1), (uint8_t )luaL_checkinteger(L,2)); return 0; }
int lb_write_u16(lua_State *L){ mhfu_mem_write_u16((uint32_t)luaL_checkinteger(L,1), (uint16_t)luaL_checkinteger(L,2)); return 0; }
int lb_write_u32(lua_State *L){ mhfu_mem_write_u32((uint32_t)luaL_checkinteger(L,1), (uint32_t)luaL_checkinteger(L,2)); return 0; }

/* f32 cells as Lua numbers */
int lb_read_f32(lua_State *L){ lua_pushnumber(L, mhfu_mem_read_f32((uint32_t)luaL_checkinteger(L,1))); return 1; }
int lb_write_f32(lua_State *L){ mhfu_mem_write_f32((uint32_t)luaL_checkinteger(L,1), (float)luaL_checknumber(L,2)); return 0; }

int lb_get_screen_state(lua_State *L){ lua_pushinteger(L, mhfu_world_screen_state()); return 1; }
int lb_get_area_index(lua_State *L){ lua_pushinteger(L, mhfu_world_area_index());  return 1; }
int lb_get_quest_timer(lua_State *L){ lua_pushinteger(L, (lua_Integer)mhfu_world_quest_timer()); return 1; }
int lb_player_pos(lua_State *L)
{
    mhfu_vec3_t position = mhfu_world_player_pos();
    lua_pushnumber(L, position.x); lua_pushnumber(L, position.y); lua_pushnumber(L, position.z);
    return 3;
}
int lb_get_player_hp(lua_State *L){ lua_pushinteger(L, (lua_Integer)mhfu_world_player_hp()); return 1; }
int lb_paint_map(lua_State *L){ (void)L; mhfu_world_paint_map(); return 0; }
