/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* What src/core/ai.cpp needs on the host to answer mhfu_entity_is_bigmonster. */
#include <map>

#include "mhfu/ai.h"
#include "mhfu/entity.h"
#include "mhfu/events.h"
#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "addresses.gen.h"
#include "internal.h"

static std::map<uint32_t, uint32_t> g_words;
static std::map<uint32_t, uint8_t> g_species;

extern "C" {
void host_word(uint32_t address, uint32_t value) { g_words[address] = value; }
void host_entity(uint32_t entity, uint8_t species) { g_species[entity] = species; }

uint32_t mhfu_mem_read_u32(uint32_t address) { return g_words[address]; }
uint8_t mhfu_entity_monster_type(uint32_t entity) { return g_species[entity]; }
uint32_t mhfu_entity_at(int) { return 0; }
uint16_t mhfu_entity_hp(uint32_t) { return 0; }
int mhfu_event_count(mhfu_event_id_t) { return 0; }
int mhfu_event_handlers(mhfu_event_id_t, mhfu_handler_t *) { return 0; }
mhfu_hook_rc_t mhfu_event_on(mhfu_event_id_t, mhfu_event_fn_t, int, const char *)
{
    return MHFU_HOOK_OK;
}
uint32_t mhfu_hook_address(mhfu_hook_id_t, uint32_t) { return 0; }
mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t, const mhfu_hook_target_t *) { return MHFU_HOOK_OK; }
int mhfu_hook_pristine(mhfu_hook_id_t, uint32_t) { return 1; }
void mhfu_log(const char *, ...) {}
}
void mhfu_own_species_chunk(uint32_t, uint32_t) {}
