/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The charge helper's pure parts (src/charge_logic.h) for the host test, through ctypes. */
#include "../src/charge_logic.h"

extern "C" {
const char *chg_host_check(const mhfu_charge_cfg_t *config) { return chg_check(config); }
int chg_host_band(uint32_t health, uint32_t max_hp) { return chg_band(health, max_hp); }
int chg_host_up_index(mhfu_charge_t *charge, uint32_t slot) { return chg_up_index(&charge->cfg, slot); }
int chg_host_pair(mhfu_charge_t *charge, uint32_t pair) { return chg_pair_discharges(&charge->cfg, pair); }
void chg_host_reset(mhfu_charge_t *charge) { chg_reset(charge); }
void chg_host_answers(mhfu_charge_t *charge) { chg_answers(charge); }
void chg_host_start(mhfu_charge_t *charge, uint32_t entity, uint32_t health) { chg_start(charge, entity, health); }
void chg_host_tick(mhfu_charge_t *charge) { chg_tick(charge); }
int chg_host_up_start(mhfu_charge_t *charge, uint32_t slot, uint32_t health, uint32_t max_hp)
{
    return chg_up_start(charge, slot, health, max_hp);
}
int chg_host_transform_start(mhfu_charge_t *charge, uint32_t slot) { return chg_transform_start(charge, slot); }
void chg_host_hit(mhfu_charge_t *charge) { chg_hit(charge); }
int chg_host_discharge(mhfu_charge_t *charge) { return chg_discharge(charge); }
int chg_host_settle(mhfu_charge_t *charge, uint32_t pair) { return chg_settle(charge, pair); }
int chg_host_wants_transform(mhfu_charge_t *charge) { return chg_wants_transform(charge); }
}
