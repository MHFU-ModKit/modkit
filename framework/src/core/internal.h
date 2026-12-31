/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Private contract between the core's translation units; mods include only include/mhfu. */
#ifndef MHFU_CORE_INTERNAL_H
#define MHFU_CORE_INTERNAL_H

#include <stdint.h>
#ifndef MHFU_HOST
#include <pspkerneltypes.h>
#else
typedef unsigned int SceSize;   /* host tests compile the core's pure parts */
#endif
#include "addresses.gen.h"
#include "mhfu/events.h"
#include "wrap.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Stack bytes of every thread that runs Lua. Nesting too deep for it is a Lua error
 * (mods/lua_host/stack.cpp); a port's fight uses 5 KB. */
#define MHFU_LUA_STACK 0x8000

/* --- events (events.cpp; the world events in world_events.cpp) --- */
typedef struct {
    mhfu_event_fn_t callback;
    int             priority;
    const char     *owner;
} mhfu_handler_t;
/* Copies id's callbacks, highest priority first, into out (MHFU_EVENT_MAX_HANDLERS of them);
 * returns how many. A copy, so a release on another thread never tears a running dispatch. */
#define MHFU_EVENT_MAX_HANDLERS 16
int  mhfu_event_handlers(mhfu_event_id_t id, mhfu_handler_t *out);
int  mhfu_event_count(mhfu_event_id_t id);
/* Calls every callback of a notify event with ctx. */
void mhfu_event_fire(mhfu_event_id_t id, const void *ctx);
/* The quest-event anchors' helpers, installed by the event install thread. */
void mhfu_event_dispatch_quest_beginning(mhfu_regs_t *regs);
void mhfu_event_dispatch_quest_entered(mhfu_regs_t *regs);
int  mhfu_event_spawn_poll_thread(SceSize args, void *argp);

/* --- code cave (cave.cpp) --- */
uint32_t *mhfu_cave_alloc(int insn_count);   /* bump allocator; 0 if exhausted */

/* --- hook arbitration (hooks.cpp, install.cpp, anchors.cpp) --- */
void mhfu_hook_init(void);
/* The word at addr as it was before any hook of the framework's wrote it. */
uint32_t mhfu_hook_original(uint32_t addr);
/* 1 while code row id's site holds what the row displaces (a call row: `jal callee`). */
int  mhfu_hook_pristine(mhfu_hook_id_t id, uint32_t base);
/* Every owner's patches, on module stop. */
void mhfu_hook_release_all(void);
/* Lands the queued patches whose words match; call only on a JIT-cold screen. */
void mhfu_hook_land_queued(void);
/* Ranged invalidate of one word: the write PPSSPP notices in a translated block. */
void mhfu_smc_patch_word(uint32_t addr, uint32_t word);
int  mhfu_hook_deferred_thread(SceSize args, void *argp);
/* Installs the quest-event anchors, then re-installs one whenever it loses our J. */
int  mhfu_event_install_thread(SceSize args, void *argp);
#ifdef MHFU_HOST
/* host tests: the game word at addr, in memory the test owns */
volatile uint32_t *mhfu_host_word(uint32_t addr);
#endif

/* --- mod table (modtable.cpp) --- */
void mhfu_mod_init_all(void);
void mhfu_mod_shutdown_all(void);

/* --- AI events (ai.cpp) --- */
void mhfu_ai_on_monster_spawn(int slot, uint32_t entity, uint8_t type, uint16_t health);
void mhfu_ai_poll_death(void);
/* The hooks the registry installs for an event's first subscriber; <0 on failure. */
int  mhfu_ai_install_overlay_loaded(void);
int  mhfu_ai_install_action(void);
/* handler(buffer, bytes) for every DATA.BIN chunk once it is decrypted, on the game thread, from the
 * overlay loader hook (installed here); <0 when the listeners are full or the hook failed. */
typedef void (*mhfu_chunk_fn)(uint32_t chunk_addr, uint32_t bytes);
int  mhfu_ai_on_chunk(mhfu_chunk_fn handler);

/* --- the second species number (own_species.cpp) --- */
/* The overlay loader's postfix gives every chunk here first. */
void mhfu_own_species_chunk(uint32_t chunk_addr, uint32_t bytes);
/* 1 while a quest may take the claimed number: claimed, not refused, the quest's code patched. */
int  mhfu_own_species_ready(void);
/* The buildTargets wrapper, behind its handlers: whether the quest lists the claimed number. */
void mhfu_own_species_note_quest(int listed);
/* inject.cpp: a registered file was loaded, or refused. */
void mhfu_own_species_loaded(uint32_t file);

/* --- files from the memory stick (inject.cpp) --- */
/* The game file read where the registered file_id's own cannot be served, size answer included. */
void mhfu_inject_stand_in(uint32_t file_id, uint32_t game_file);

/* --- quest (quest.cpp) --- */
/* The buildTargets wrapper, queued for the first QUEST_TARGETS_BUILDING subscriber. */
int  mhfu_quest_install_targets(void);

/* --- extra RAM (xram.cpp) --- */
/* First word of a PAC's skeleton sub; the joint builder reads a bone count after it. */
#define MHFU_SKELETON_MAGIC 0xC0000000u
/* Picks the raw window once: the emulator's extra RAM, or none. */
void mhfu_xram_init(void);

#ifdef __cplusplus
} /* extern "C" */

/* --- the status block, struct FW_STATUS (addresses.toml) ---
 * Heartbeats and counters a debugger reads to tell a live framework from a dead one; it finds
 * the block by CANARY. Data only. One block in the PRX's data for every unit that counts, host
 * tests included. */
inline volatile uint32_t mhfu_status_block[MHFU_FW_STATUS_SIZE / 4] = {MHFU_FW_CANARY,
                                                                      MHFU_FW_LAYOUT};

/* One more in the u32 field at offset, an MHFU_FW_STATUS_* counter. */
static inline void mhfu_status_add(uint32_t offset)
{
    volatile uint32_t *field = &mhfu_status_block[offset / 4];
    *field = *field + 1;
}

/* One pass of thread, an MHFU_FW_THREAD_* number. */
static inline void mhfu_status_beat(int thread)
{
    mhfu_status_add(MHFU_FW_STATUS_BEATS + 4u * (uint32_t)(thread - 1));
}

/* One dispatch of event id. */
static inline void mhfu_status_event(mhfu_event_id_t id)
{
    if ((unsigned)id < MHFU_FW_STATUS_EVENTS_COUNT)
        mhfu_status_add(MHFU_FW_STATUS_EVENTS + 4u * (uint32_t)id);
}
#endif

#endif /* MHFU_CORE_INTERNAL_H */
