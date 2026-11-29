/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.capture bindings over the core's framebuffer capture; declared in lua/meta/mhfu.d.lua. */
#include "mhfu/mhfu.h"
#include "internal.h"
#include "lua_host.h"

int lb_capture(lua_State *L)
{
    int enable = lua_toboolean(L, 1);
    if (enable && !lua_isnoneornil(L, 2)) {
        int scale       = (int)luaL_optinteger(L, 2, 2);
        int interval_ms = (int)luaL_optinteger(L, 3, 66);
        const char *path = luaL_optstring(L, 4, 0);
        mhfu_capture_configure(scale, interval_ms, path);
    }
    lua_pushboolean(L, mhfu_capture_set(enable));
    return 1;
}

int lb_capture_status(lua_State *L)
{
    int frames = 0, kilobytes = 0, errors = 0;
    int active = mhfu_capture_status(&frames, &kilobytes, &errors);
    lua_pushboolean(L, active);
    lua_pushinteger(L, frames);
    lua_pushinteger(L, kilobytes);
    lua_pushinteger(L, errors);
    return 4;
}
