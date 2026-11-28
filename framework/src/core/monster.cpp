/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Monster names for logs (mhfu/ids.h). */
#include "mhfu/ids.h"
#include <stdio.h>

extern "C" const char *mhfu_monster_name(unsigned int type)
{
    switch ((mhfu_monster_type_t)(type & 0xFF)) {
        case MHFU_MONSTER_ANTEKA:   return "ANTEKA";
        case MHFU_MONSTER_POPO:     return "POPO";
        case MHFU_MONSTER_TIGREX:   return "TIGREX";
        case MHFU_MONSTER_GIADROME: return "GIADROME";
        default: break;
    }
    static char name[8];
    snprintf(name, sizeof(name), "0x%02X", type & 0xFF);
    return name;
}
