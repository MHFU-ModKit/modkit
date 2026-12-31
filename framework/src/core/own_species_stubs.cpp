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

/* Behind a writer of the species byte, the entity in s0: its family goes to ENTITY.FAMILY, and
 * the claimed number's gets its own vtable before anything calls through entity + 0. */
extern "C" uint32_t mhfu_own_build_family(uint32_t original, const mhfu_hook_target_t *target)
{
    uint32_t *stub = target->at;
    if (target->cap < OWN_FAMILY_WORDS) return 0;
    const own_family_t *own = (const own_family_t *)target->inputs;
    const uint32_t table = (uint32_t)(uintptr_t)own->table;
    stub[0] = mips_lbu(MIPS_REG_T8, MHFU_ENTITY_SPECIES, MIPS_REG_S0);
    stub[1] = mips_lui(MIPS_REG_T9, TABLE_HI(table));
    stub[2] = mips_addu(MIPS_REG_T9, MIPS_REG_T9, MIPS_REG_T8);
    stub[3] = mips_lbu(MIPS_REG_T9, (int16_t)table, MIPS_REG_T9);
    stub[4] = mips_sb(MIPS_REG_T9, MHFU_ENTITY_FAMILY, MIPS_REG_S0);
    stub[5] = mips_addiu(MIPS_REG_T8, MIPS_REG_T8, (int16_t)-(int)own->number);   /* 0: its own */
    stub[6] = mips_lw(MIPS_REG_T9, 0, MIPS_REG_S0);
    stub[7] = mips_lui(MIPS_REG_AT, TABLE_HI(own->vtable));
    stub[8] = mips_addiu(MIPS_REG_AT, MIPS_REG_AT, (int16_t)own->vtable);
    stub[9] = mips_movz(MIPS_REG_T9, MIPS_REG_AT, MIPS_REG_T8);
    stub[10] = mips_j(original);
    stub[11] = mips_sw(MIPS_REG_T9, 0, MIPS_REG_S0);
    return (uint32_t)(uintptr_t)stub;
}

/* On the call of ATTACK_TABLE_SETTER, the entity in a1: the claimed number's gets its handle. */
extern "C" uint32_t mhfu_own_build_attacks(uint32_t original, const mhfu_hook_target_t *target)
{
    uint32_t *stub = target->at;
    if (target->cap < OWN_ATTACK_WORDS) return 0;
    const own_attacks_t *own = (const own_attacks_t *)target->inputs;
    const uint32_t handle = (uint32_t)(uintptr_t)own->handle;
    stub[0] = mips_lbu(MIPS_REG_T8, MHFU_ENTITY_SPECIES, MIPS_REG_A1);
    stub[1] = mips_lui(MIPS_REG_T9, TABLE_HI(handle));
    stub[2] = mips_lw(MIPS_REG_T9, (int16_t)handle, MIPS_REG_T9);
    stub[3] = mips_addiu(MIPS_REG_T8, MIPS_REG_T8, (int16_t)-(int)own->number);   /* 0: its own */
    stub[4] = mips_j(original);
    stub[5] = mips_movz(MIPS_REG_A3, MIPS_REG_T9, MIPS_REG_T8);
    return (uint32_t)(uintptr_t)stub;
}
