/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Rendered by `mhfu own-species` from BOOT.BIN and the overlays; do not edit. */
static_assert(MHFU_OWN_SPECIES == 0x48 && MHFU_OWN_SPECIES_FAMILY == 0x4b,
              "render again");
#define OWN_FAMILY_OVERLAY "em75.ovl"
static const uint32_t k_game_task_loads[] = {
    0x09aad1a4u,
    0x09ab68fcu,
    0x09ac5438u,
    0x09ac5440u,
    0x09ac5630u,
    0x09ac5770u,
    0x09ac58d0u,
    0x09ac5d34u,
    0x09ac5e70u,
    0x09ac9c10u,
    0x09ad3e34u,
    0x09ad3e40u,
    0x09ad631cu,
    0x09ad6374u,
    0x09ad7210u,
    0x09ad85a8u,
    0x09b83ff8u,
    0x09b86280u,
};
static const uint32_t k_game_sub_loads[] = {
    0x09c69774u,
};
static const uint32_t k_em_loads[] = {
    0x09d1c978u,
    0x09d25f44u,
    0x09d26800u,
    0x09d269a8u,
    0x09d26dccu,
    0x09d26ffcu,
    0x09d27064u,
    0x09d273d0u,
    0x09d27904u,
    0x09d27b1cu,
    0x09d27c7cu,
    0x09d281f0u,
    0x09d28764u,
    0x09d287f4u,
    0x09d28880u,
    0x09d2a51cu,
    0x09d2e138u,
    0x09d31d94u,
    0x09d33de4u,
    0x09d35344u,
    0x09d35378u,
    0x09d355acu,
    0x09d355dcu,
    0x09d35cf4u,
    0x09d36310u,
    0x09d36ca4u,
    0x09d36e34u,
    0x09d36e7cu,
    0x09d36e88u,
    0x09d36e94u,
    0x09d36ea0u,
    0x09d36ec4u,
    0x09d36ee8u,
    0x09d36f00u,
    0x09d36f9cu,
    0x09d36fa8u,
    0x09d36fe4u,
    0x09d36ff0u,
    0x09d37304u,
    0x09d37334u,
    0x09d3776cu,
    0x09d37f1cu,
    0x09d37f34u,
    0x09d3800cu,
    0x09d38024u,
    0x09d380e4u,
    0x09d381acu,
    0x09d3ba18u,
    0x09d3db90u,
    0x09d3dd68u,
    0x09d3de20u,
    0x09d3f340u,
    0x09d4b75cu,
    0x09d4b7b8u,
};
static const own_table_t k_tables[] = {
    {0x0893914cu, 0x1u},
    {0x0899bf40u, 0x4u},
    {0x089aa1c8u, 0x1u},
    {0x089ab79cu, 0x1u},
    {0x089abd18u, 0x8u},
    {0x09bb89b0u, 0x1d0u},
    {0x09bc8400u, 0x6u},
    {0x09bcdc50u, 0x1u},
    {0x09bd3780u, 0x4u},
    {0x09c0ccf8u, 0x4u},
    {0x09cd8f7cu, 0x34u},
    {0x09ceef90u, 0x4u},
};
static const own_word_t k_set_words[] = {
    {0x09d4b510u, 0x3c0309d6u},
    {0x09d4b514u, 0x24630768u},
    {0x09d4b958u, 0x3c0309d6u},
    {0x09d4b95cu, 0x24630768u},
    {0x09d4b9c0u, 0x3c0309d6u},
    {0x09d4b9c4u, 0x24630768u},
};
/* 1026 uses of the number the binaries do not settle:
 * eboot opaque 22
 * eboot store 43
 * eboot unknown 57
 * eboot virtual 5
 * em75 opaque 4
 * em75 store 2
 * em75 unknown 1
 * em75 virtual 4
 * game_sub opaque 60
 * game_sub store 41
 * game_sub unknown 54
 * game_task opaque 196
 * game_task returned 3
 * game_task store 202
 * game_task unknown 329
 * game_task virtual 3
 */
