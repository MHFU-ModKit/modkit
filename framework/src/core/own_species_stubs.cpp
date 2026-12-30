/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
#include "mhfu/hooks.h"
#include "mhfu/mips.h"
#include "addresses.gen.h"
#include "own_species_stubs.h"

#define TABLE_HI(table) ((uint16_t)(((table) + 0x8000u) >> 16))

/* Reached with the number in a0: the engine's overlay choice gets its family instead. */
extern "C" uint32_t mhfu_own_build_choose(uint32_t original, const mhfu_hook_target_t *target)
{
    (void)original;
    uint32_t *stub = target->at;
    if (target->cap < OWN_STUB_WORDS) return 0;
    const uint32_t table = (uint32_t)(uintptr_t)target->inputs;
    stub[0] = mips_lui(MIPS_REG_T9, TABLE_HI(table));
    stub[1] = mips_addu(MIPS_REG_T9, MIPS_REG_T9, MIPS_REG_A0);
    stub[2] = mips_lbu(MIPS_REG_A0, (int16_t)table, MIPS_REG_T9);
    stub[3] = mips_j(MHFU_SPECIES_OVERLAY_FILE);
    stub[4] = MIPS_NOP;
    mhfu_hook_flush_caches();
    return (uint32_t)(uintptr_t)stub;
}

/* Behind a writer of the species byte, the entity in s0: its family goes to ENTITY.FAMILY. */
extern "C" uint32_t mhfu_own_build_family(uint32_t original, const mhfu_hook_target_t *target)
{
    uint32_t *stub = target->at;
    if (target->cap < OWN_STUB_WORDS) return 0;
    const uint32_t table = (uint32_t)(uintptr_t)target->inputs;
    stub[0] = mips_lbu(MIPS_REG_T8, MHFU_ENTITY_SPECIES, MIPS_REG_S0);
    stub[1] = mips_lui(MIPS_REG_T9, TABLE_HI(table));
    stub[2] = mips_addu(MIPS_REG_T9, MIPS_REG_T9, MIPS_REG_T8);
    stub[3] = mips_lbu(MIPS_REG_T9, (int16_t)table, MIPS_REG_T9);
    stub[4] = mips_j(original);
    stub[5] = mips_sb(MIPS_REG_T9, MHFU_ENTITY_FAMILY, MIPS_REG_S0);
    mhfu_hook_flush_caches();
    return (uint32_t)(uintptr_t)stub;
}
