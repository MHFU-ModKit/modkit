/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.brain_* bindings over the memory-stick AI scripts (src/brain.cpp); declared in
 * meta/monster-ai.d.lua. */
#include "mhfu/brain.h"
#include "addresses.gen.h"
#include "lua_host.h"

/* the path as inject_register takes it */
int lb_brain_install(lua_State *L)
{
    const char *path = luaL_checkstring(L, 1);
    const int row = lua_isnoneornil(L, 2)
                        ? mhfu_brain_install(path)
                        : mhfu_brain_install_row(path, (int)luaL_checkinteger(L, 2));
    if (row < 0) {
        lua_pushnil(L);
        lua_pushfstring(L, "brain_install %s: %s", path, mhfu_brain_error(row));
        return 2;
    }
    lua_pushinteger(L, row);
    return 1;
}

int lb_brain_status(lua_State *L)
{
    mhfu_brain_status_t status;
    if (!mhfu_brain_status((int)luaL_checkinteger(L, 1), &status)) {
        lua_pushnil(L);
        return 1;
    }
    lua_createtable(L, 0, 6);
    lua_pushinteger(L, (lua_Integer)status.id);
    lua_setfield(L, -2, "id");
    lua_pushinteger(L, (lua_Integer)status.image);
    lua_setfield(L, -2, "image");
    lua_pushinteger(L, (lua_Integer)status.size);
    lua_setfield(L, -2, "size");
    lua_pushinteger(L, (lua_Integer)status.headers);
    lua_setfield(L, -2, "headers");
    lua_pushinteger(L, (lua_Integer)status.patched);
    lua_setfield(L, -2, "patched");
    lua_createtable(L, MHFU_SCRIPT_HEADERS_COUNT, 0);
    int map_count = 0;
    for (int header = 0; header < MHFU_SCRIPT_HEADERS_COUNT; header++) {
        if (!(status.words & (1u << header))) continue;
        lua_pushinteger(L, header);
        lua_rawseti(L, -2, ++map_count);
    }
    lua_setfield(L, -2, "maps");
    return 1;
}
