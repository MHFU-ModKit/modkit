/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Keeps Lua inside the stack of the thread it runs on. Lua only counts nested C calls, and one
 * costs 200 to 850 bytes; here the limit is wherever the stack runs low. */
#include <stdint.h>

#include "stack.h"

#define CALLS       200u    /* Lua's own limit, for a deep stack */
#define ROOM_CALL   8192u   /* a call may still start: a binding, and the engine function it calls */
#define ROOM_RAISE  4096u   /* an error may still be raised */

static uintptr_t g_floor;

void mhfu_lua_stack_floor(uintptr_t floor) { g_floor = floor; }

/* luaE_checkcstack reads a limit equal to depth as "C stack overflow", and one far below it as an
 * error inside the handling of one, which unwinds without calling anything more. */
unsigned mhfu_lua_call_limit(unsigned depth)
{
    uintptr_t left = (uintptr_t)__builtin_frame_address(0) - g_floor;
    if (left < ROOM_RAISE) return 1;
    return left < ROOM_CALL && depth < CALLS ? depth : CALLS;
}
