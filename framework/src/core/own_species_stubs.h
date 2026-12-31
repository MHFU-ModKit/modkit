/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The stubs of own_species.cpp's rows. Both read the number -> family table, use only scratch
 * registers besides the one they map, keep no frame and have no branch. */
#ifndef MHFU_OWN_SPECIES_STUBS_H
#define MHFU_OWN_SPECIES_STUBS_H

#include <stdint.h>

#define OWN_STUB_WORDS   6
#define OWN_FAMILY_WORDS 12

/* target->inputs of an "own.family" row. */
typedef struct {
    const uint8_t *table;    /* 256 bytes */
    uint32_t       number;   /* the claimed one */
    uint32_t       vtable;   /* what its entities get at +0 */
} own_family_t;

/* target->inputs of an "own.map" row. */
typedef struct {
    const uint8_t *table;   /* 256 bytes */
    uint8_t        reg;     /* the register holding the number */
    uint32_t       jump;    /* where the stub goes on, 0: what the row stands in for */
} own_map_t;

#endif /* MHFU_OWN_SPECIES_STUBS_H */
