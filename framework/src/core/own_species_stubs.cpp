/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
#include "mhfu/hooks.h"
#include "mhfu/mips.h"
#include "addresses.gen.h"
#include "own_species_stubs.h"

#define TABLE_HI(table) ((uint16_t)(((table) + 0x8000u) >> 16))

/* Reached with the number in a register: the callee gets its family there instead. */
extern "C" uint32_t mhfu_own_build_map(uint32_t original, const mhfu_hook_target_t *target)
{
    uint32_t *stub = target->at;
    if (target->cap < OWN_STUB_WORDS) return 0;
    const own_map_t *map = (const own_map_t *)target->inputs;
    const uint32_t table = (uint32_t)(uintptr_t)map->table;
    stub[0] = mips_lui(MIPS_REG_T9, TABLE_HI(table));
    stub[1] = mips_addu(MIPS_REG_T9, MIPS_REG_T9, map->reg);
    stub[2] = mips_lbu(map->reg, (int16_t)table, MIPS_REG_T9);
    stub[3] = mips_j(map->jump ? map->jump : original);
    stub[4] = MIPS_NOP;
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
    return (uint32_t)(uintptr_t)stub;
}
