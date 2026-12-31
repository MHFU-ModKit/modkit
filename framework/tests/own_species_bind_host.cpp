/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* mhfu.own_species_tables (bind_own_species.cpp) in a Lua of the test's. */
#include <string.h>

#include "mhfu/own_species.h"
#include "lua_host.h"

int lb_own_species_tables(lua_State *L);

static mhfu_own_tables_t g_got;

extern "C" {
int mhfu_own_species_claim(mhfu_monster_type_t, const char *) { return 0; }
int mhfu_own_species_family(int number) { return number; }
int mhfu_own_species_tables(int, const mhfu_own_tables_t *tables)
{
    g_got = *tables;
    return 1;
}

/* Runs script with `tables` the binding; 0 when it ran, and out what it handed over. */
int host_run(const char *script, mhfu_own_tables_t *out)
{
    lua_State *L = luaL_newstate();
    lua_register(L, "tables", lb_own_species_tables);
    memset(&g_got, 0, sizeof g_got);
    const int failed = luaL_dostring(L, script);
    *out = g_got;
    lua_close(L);
    return failed;
}
}
