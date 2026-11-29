/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The charge helper's arithmetic and state machine (mhfu/charge.h), on the block em_vhook keeps.
 * Free of PSP headers and of game memory, so the host test compiles it (tests/charge_host.cpp);
 * em_vhook.cpp's brain reads the monster and calls these. */
#ifndef MHFU_CORE_CHARGE_LOGIC_H
#define MHFU_CORE_CHARGE_LOGIC_H

#include <stdint.h>

#include "mhfu/charge.h"

typedef volatile mhfu_charge_t chg_t;

/* Why a configuration cannot run, or NULL. */
static inline const char *chg_check(const mhfu_charge_cfg_t *config)
{
    if (config->up_count > MHFU_CHARGE_MAX_UPS) return "too many charge-ups";
    if (config->pair_count > MHFU_CHARGE_MAX_PAIRS) return "too many discharge pairs";
    if (config->transform != MHFU_CHARGE_NO_SLOT && config->transform >= MHFU_EM_MOVES_MOVES_COUNT)
        return "a transform slot past the registry";
    for (unsigned up_index = 0; up_index < config->up_count; up_index++) {
        if (config->ups[up_index].slot >= MHFU_EM_MOVES_MOVES_COUNT) return "a charge-up slot past the registry";
        for (int tier = 0; tier < 4; tier++)
            if (config->ups[up_index].gain[tier] < 0 || config->ups[up_index].gain[tier] > MHFU_CHARGE_FULL)
                return "a gain is 0..100";
    }
    if (config->chip_gauge < 0 || config->chip_gauge > MHFU_CHARGE_FULL
        || config->chip_durability < 0 || config->chip_durability > MHFU_CHARGE_FULL)
        return "a chip is 0..100";
    return 0;
}

/* The HP band of a charge-up's gain: 0 at or above 95 % of max_hp, 1 at or above 75 %, 2 at or
 * above 40 %, else 3; no maximum reads as full HP. */
static inline int chg_band(uint32_t health, uint32_t max_hp)
{
    if (!max_hp || health * 100u >= 95u * max_hp) return 0;
    if (health * 100u >= 75u * max_hp) return 1;
    return health * 100u >= 40u * max_hp ? 2 : 3;
}

/* The index of the charge-up of own-move slot `slot`, or -1. */
static inline int chg_up_index(const volatile mhfu_charge_cfg_t *config, uint32_t slot)
{
    for (uint32_t index = 0; index < config->up_count && index < MHFU_CHARGE_MAX_UPS; index++)
        if (config->ups[index].slot == slot) return (int)index;
    return -1;
}

/* The host pair is in the discharge set. */
static inline int chg_pair_discharges(const volatile mhfu_charge_cfg_t *config, uint32_t pair)
{
    for (uint32_t index = 0; index < config->pair_count && index < MHFU_CHARGE_MAX_PAIRS; index++)
        if (config->pairs[index].main == (pair >> 8) && config->pairs[index].sub == (pair & 0xFF)) return 1;
    return 0;
}

/* A new monster, or none: the state after the configuration goes back to nothing seen. */
static inline void chg_reset(chg_t *charge)
{
    for (unsigned index = 0; index < MHFU_CHARGE_ANSWERS_N; index++) charge->answers[index] = 0;
    charge->entity = 0;
    charge->gauge = charge->durability = charge->cooldown = 0;
    charge->charged = charge->seen = charge->hp = charge->xform_at = 0;
    charge->up_starts = charge->transforms = charge->discharges = charge->hits = 0;
}

/* What the query slot says for the state: "charged" and "the cooldown runs", nothing else. */
static inline void chg_answers(chg_t *charge)
{
    for (unsigned index = 0; index < MHFU_CHARGE_ANSWERS_N; index++) charge->answers[index] = 0;
    charge->answers[MHFU_CHARGE_QUERY_CHARGED] = charge->charged != 0;
    charge->answers[MHFU_CHARGE_QUERY_COOLDOWN] = charge->cooldown > 0;
}

/* The first AI step: the baseline the hits are measured against. */
static inline void chg_start(chg_t *charge, uint32_t entity, uint32_t health)
{
    charge->entity = entity;
    charge->hp = health;
    charge->seen = 1;
}

/* One AI frame of the cooldown, which only runs while the monster is not charged. */
static inline void chg_tick(chg_t *charge)
{
    if (!charge->charged && charge->cooldown > 0) charge->cooldown--;
}

/* The move player took own move `slot`: a charge-up raises the gauge by the HP band and starts
 * the cooldown (1); a charged monster takes nothing. */
static inline int chg_up_start(chg_t *charge, uint32_t slot, uint32_t health, uint32_t max_hp)
{
    const int up_index = chg_up_index(&charge->cfg, slot);
    if (up_index < 0 || charge->charged) return 0;
    int32_t new_gauge = charge->gauge + charge->cfg.ups[up_index].gain[chg_band(health, max_hp)];
    if (new_gauge > MHFU_CHARGE_FULL) new_gauge = MHFU_CHARGE_FULL;
    charge->gauge = new_gauge;
    charge->cooldown = charge->cfg.cooldown_up;
    charge->up_starts++;
    return 1;
}

/* The move player took the transform's slot (1): charged, full gauge and durability. */
static inline int chg_transform_start(chg_t *charge, uint32_t slot)
{
    if (charge->cfg.transform == MHFU_CHARGE_NO_SLOT || slot != charge->cfg.transform) return 0;
    charge->charged = 1;
    charge->durability = charge->gauge = MHFU_CHARGE_FULL;
    charge->transforms++;
    return 1;
}

/* A hit: the gauge's chip while not charged, the durability's while charged. */
static inline void chg_hit(chg_t *charge)
{
    volatile int32_t *value = charge->charged ? &charge->durability : &charge->gauge;
    const int32_t chip = charge->charged ? charge->cfg.chip_durability : charge->cfg.chip_gauge;
    *value = *value > chip ? *value - chip : 0;
    charge->hits++;
}

/* Charged to not: gauge and durability 0, the cooldown starts; 1 on that edge. */
static inline int chg_discharge(chg_t *charge)
{
    if (!charge->charged) return 0;
    charge->charged = 0;
    charge->gauge = charge->durability = 0;
    charge->cooldown = charge->cfg.cooldown_out;
    charge->discharges++;
    return 1;
}

/* A charged monster in a discharge pair or with no durability left discharges; 1 on that edge. */
static inline int chg_settle(chg_t *charge, uint32_t pair)
{
    if (!charge->charged) return 0;
    if (charge->durability > 0 && !chg_pair_discharges(&charge->cfg, pair)) return 0;
    return chg_discharge(charge);
}

/* The gauge is full, nothing is charged and a transform is set: the helper plays it. */
static inline int chg_wants_transform(const chg_t *charge)
{
    return !charge->charged && charge->gauge >= MHFU_CHARGE_FULL && charge->cfg.transform != MHFU_CHARGE_NO_SLOT;
}

#endif /* MHFU_CORE_CHARGE_LOGIC_H */
