/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.quest_* and mhfu.own_species_* bindings; declared in lua/meta/mhfu.d.lua. */
#include "mhfu/hooks.h"
#include "mhfu/ids.h"
#include "mhfu/own_species.h"
#include "mhfu/quest.h"
#include "mhfu/types.h"
#include "lua_host.h"

int lb_quest_has(lua_State *L)
{
    lua_pushboolean(L, mhfu_quest_has((mhfu_quest_t)luaL_checkinteger(L,1),
                                      (mhfu_monster_type_t)luaL_checkinteger(L,2)));
    return 1;
}
int lb_quest_replace_monster(lua_State *L)
{
    mhfu_hook_rc_t result = mhfu_quest_replace_monster(
        (mhfu_quest_t)luaL_checkinteger(L,1),
        (mhfu_monster_type_t)luaL_checkinteger(L,2),
        (mhfu_monster_type_t)luaL_checkinteger(L,3));
    lua_pushboolean(L, result == MHFU_HOOK_OK);
    return 1;
}
int lb_quest_add_monster(lua_State *L)
{
    float x = (float)luaL_optnumber(L, 3, 0.0);
    float z = (float)luaL_optnumber(L, 4, 0.0);
    mhfu_hook_rc_t result = mhfu_quest_add_monster(
        (mhfu_quest_t)luaL_checkinteger(L,1),
        (mhfu_monster_type_t)luaL_checkinteger(L,2), x, z);
    lua_pushboolean(L, result == MHFU_HOOK_OK);
    return 1;
}
int lb_quest_monster_count(lua_State *L)
{
    lua_pushinteger(L, mhfu_quest_monster_count((mhfu_quest_t)luaL_checkinteger(L,1)));
    return 1;
}
int lb_quest_first_monster(lua_State *L)
{
    lua_pushinteger(L, mhfu_quest_first_monster((mhfu_quest_t)luaL_checkinteger(L,1)));
    return 1;
}
int lb_own_species_claim(lua_State *L)
{
    const int number = mhfu_own_species_claim((mhfu_monster_type_t)luaL_checkinteger(L,1),
                                              luaL_checkstring(L,2));
    if (number) lua_pushinteger(L, number);
    else lua_pushnil(L);
    return 1;
}
int lb_own_species_family(lua_State *L)
{
    lua_pushinteger(L, mhfu_own_species_family((int)luaL_checkinteger(L,1)));
    return 1;
}
