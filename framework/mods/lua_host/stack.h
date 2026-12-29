/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
#ifndef MHFU_LUA_STACK_H
#define MHFU_LUA_STACK_H

#include <stdint.h>

/* The lowest address of the running thread's stack; set at every entry into the VM. */
void mhfu_lua_stack_floor(uintptr_t floor);

/* LUAI_MAXCCALLS (src/third_party.h). */
extern "C" unsigned mhfu_lua_call_limit(unsigned depth);

#endif /* MHFU_LUA_STACK_H */
