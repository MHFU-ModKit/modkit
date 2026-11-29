/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The fatigue helper's pure parts (src/fatigue_logic.h) for the host test, through ctypes. */
#include "../src/fatigue_logic.h"

extern "C" {
int32_t fat_host_low(int32_t gauge_max) { return fat_low(gauge_max); }
int32_t fat_host_gauge(int32_t max, int32_t stamina, int tired, int32_t gauge_max)
{
    return fat_gauge(max, stamina, tired, gauge_max);
}
const char *fat_host_check(const mhfu_fatigue_cfg_t *config) { return fat_check(config); }
int32_t fat_host_pair_cost(mhfu_fatigue_t *fatigue, uint32_t main, uint32_t sub)
{
    return fat_pair_cost(&fatigue->cfg, main, sub);
}
int32_t fat_host_own_cost(mhfu_fatigue_t *fatigue, uint32_t slot) { return fat_own_cost(&fatigue->cfg, slot); }
int fat_host_low_hp(uint32_t health, uint32_t max_hp, uint32_t pct) { return fat_low_hp(health, max_hp, pct); }
void fat_host_reset(mhfu_fatigue_t *fatigue) { fat_reset(fatigue); }
void fat_host_start(mhfu_fatigue_t *fatigue, uint32_t roll, uint32_t pair) { fat_start(fatigue, roll, pair); }
void fat_host_charge(mhfu_fatigue_t *fatigue, int32_t cost, int low_hp) { fat_charge(fatigue, cost, low_hp); }
int fat_host_settle(mhfu_fatigue_t *fatigue, int enraged) { return fat_settle(fatigue, enraged); }
int fat_host_tick(mhfu_fatigue_t *fatigue) { return fat_tick(fatigue); }
}
