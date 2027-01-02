/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.own_species_* bindings; declared in lua/meta/mhfu.d.lua. */
#include <string.h>

#include "mhfu/own_species.h"
#include "lua_host.h"

int lb_own_species_claim(lua_State *L)
{
    const int number = mhfu_own_species_claim((mhfu_monster_type_t)luaL_checkinteger(L,1),
                                              luaL_checkstring(L,2));
    if (number) lua_pushinteger(L, number);
    else lua_pushnil(L);
    return 1;
}
int lb_own_species_tables(lua_State *L)
{
    static const struct { const char *name; uint32_t mhfu_own_tables_t::*field; } k_fields[] = {
        {"hurtboxes", &mhfu_own_tables_t::hurtboxes}, {"hitzones", &mhfu_own_tables_t::hitzones},
        {"actions", &mhfu_own_tables_t::actions},     {"attacks", &mhfu_own_tables_t::attacks},
        {"sets", &mhfu_own_tables_t::sets},           {"movement", &mhfu_own_tables_t::movement},
    };
    const int number = (int)luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TTABLE);
    mhfu_own_tables_t tables = {};
    for (lua_pushnil(L); lua_next(L, 2); lua_pop(L, 1)) {
        const char *key = lua_type(L, -2) == LUA_TSTRING ? lua_tostring(L, -2) : "";
        int known = 0;
        for (const auto &entry : k_fields) {
            if (strcmp(key, entry.name) != 0) continue;
            tables.*entry.field = (uint32_t)luaL_checkinteger(L, -1);
            known = 1;
        }
        if (!known) return luaL_error(L, "no table '%s'", key);
    }
    lua_pushboolean(L, mhfu_own_species_tables(number, &tables));
    return 1;
}
int lb_own_species_family(lua_State *L)
{
    lua_pushinteger(L, mhfu_own_species_family((int)luaL_checkinteger(L,1)));
    return 1;
}
