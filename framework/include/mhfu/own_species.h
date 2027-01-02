/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* A second species number that runs a family's code: the engine takes a monster of that number for
 * the family's, while its table rows, its model file and ENTITY.SPECIES are its own.
 *
 * Its kills, captures and size records never reach the save; the quest's rewards count them.
 *
 * One number per game start, and only the Tigrex can be the family. The claim is refused for good
 * once a word of the game differs from the one the load list was made from.
 *
 * A quest takes the number (quest.h) only once it is ready: claimed before the game read the
 * quest's code, so at boot rather than in the village.
 *
 * Where the file at path is missing or too big, the number gets the family's model.
 *
 * Its monsters have a vtable of their own, a copy of the family's. In a quest whose list holds the
 * number, the big-monster vtable seams (em_vhook.h) take only such a monster: every mhfu_em_* call
 * acts on it, and a native beside it, one of an earlier wave included, stays as the game has it.
 *
 * Without tables of its own the number fights with the family's (mhfu_own_species_tables). */
#ifndef MHFU_OWN_SPECIES_H
#define MHFU_OWN_SPECIES_H

#include <stdint.h>
#include "mhfu/ids.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Addresses of memory that stays as long as the game runs (mhfu_reserve); 0 is the family's. */
typedef struct {
    uint32_t hurtboxes;   /* for SPECIES.HURTBOX_SET */
    uint32_t hitzones;    /* for SPECIES.HITZONE_STATES */
    uint32_t actions;     /* for ACTION_LISTS */
    uint32_t attacks;     /* a word with its ATTACK_RECORD array's address */
    uint32_t sets;        /* HIT_VOLUME set pointers: the framework writes the game's
                           * EM75_VOLUME_SETS first, the number's own follow */
    uint32_t movement;    /* for SPECIES.MOVEMENT */
} mhfu_own_tables_t;

/* The number for {family, the model PAC at path on the memory stick}, 0 when there is none. The
 * same pair gives the same number again, and reads the file's size again. */
int mhfu_own_species_claim(mhfu_monster_type_t family, const char *path);

/* The claimed number's tables; 0 when number is not it or an address is none. The rows' words
 * are written as soon as the game holds them; new addresses of attacks or sets wait for the next
 * load of the family's overlay, both together, and the same ones are live at once. While the
 * number's model file is refused, it has the family's. */
int mhfu_own_species_tables(int number, const mhfu_own_tables_t *tables);

/* The species whose code number runs: the family of the claimed number, else number. */
int mhfu_own_species_family(int number);

/* The vtable `vtable` stands for: the family's where it is the claimed number's copy. */
uint32_t mhfu_own_species_class(uint32_t vtable);

/* 1 in a quest whose monster list holds the claimed number, in any wave. */
int mhfu_own_species_listed(void);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_OWN_SPECIES_H */
