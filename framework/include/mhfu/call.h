/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Calling the game's own functions from C. */
#ifndef MHFU_CALL_H
#define MHFU_CALL_H

#include <stdint.h>

/* address(a0..a6) on a stack aligned to 16 bytes (src/core/call.S); its v0. The game's VFPU code
 * stores quads (sv.q) into its frame, which need 16, and psp-gcc keeps frames at 8: called
 * straight from C, the first such store halts the game. Every call into the game goes through
 * here, with word arguments only (an integer or a pointer). */
#ifdef __cplusplus
extern "C" uint32_t mhfu_call(uint32_t address, uint32_t a0 = 0, uint32_t a1 = 0, uint32_t a2 = 0,
                              uint32_t a3 = 0, uint32_t arg4 = 0, uint32_t arg5 = 0,
                              uint32_t arg6 = 0);
/* the same for a function that returns a float: its $f0 */
extern "C" float mhfu_call_f32(uint32_t address, uint32_t a0 = 0, uint32_t a1 = 0, uint32_t a2 = 0);
#else
uint32_t mhfu_call(uint32_t address, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3, uint32_t arg4,
                   uint32_t arg5, uint32_t arg6);
#endif

#endif /* MHFU_CALL_H */
