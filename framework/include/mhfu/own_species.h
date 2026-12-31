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
 * Where the file at path is missing or too big, the number gets the family's model. */
#ifndef MHFU_OWN_SPECIES_H
#define MHFU_OWN_SPECIES_H

#include "mhfu/ids.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The number for {family, the model PAC at path on the memory stick}, 0 when there is none. The
 * same pair gives the same number again. */
int mhfu_own_species_claim(mhfu_monster_type_t family, const char *path);

/* The species whose code number runs: the family of the claimed number, else number. */
int mhfu_own_species_family(int number);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_OWN_SPECIES_H */
