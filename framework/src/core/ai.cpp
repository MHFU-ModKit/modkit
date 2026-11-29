/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Big-monster AI events (mhfu/ai.h): dispatchers over the action picker, the slot loops, the
 * action executor and the AI tick, the hook the registry installs for each event's first
 * subscriber, the spawn, damage and death edges of the registry poll, and the polls carried
 * modules add to it (mhfu_ai_add_poll). */
#include "mhfu/ai.h"
#include "mhfu/mips.h"
#include "mhfu/log.h"
#include "mhfu/entity.h"
#include "addresses.gen.h"
#include "internal.h"

#define OWNER "mhfu_ai"

/* The picker's vtable slot per species; all four share MHFU_ACTION_PICKER. Listed so an
 * unmapped species is never hooked by accident. */
static const struct { const char *name; uint32_t slot; } k_picker_slots[] = {
    { "popo",     MHFU_POPO_VTABLE     + MHFU_MONSTER_VTABLE_PICK_ACTION },
    { "anteka",   MHFU_ANTEKA_VTABLE   + MHFU_MONSTER_VTABLE_PICK_ACTION },
    { "tigrex",   MHFU_TIGREX_VTABLE   + MHFU_MONSTER_VTABLE_PICK_ACTION },
    { "giadrome", MHFU_GIADROME_VTABLE + MHFU_MONSTER_VTABLE_PICK_ACTION },
};

/* EBOOT slot loop in the AI tick: $s1 = slot, $s2 = entity, $s0 = entity + 2*slot. */
#define SLOT_LOOP_WORD0     mips_sll (MIPS_REG_V0, MIPS_REG_S1, 6)
#define SLOT_LOOP_WORD1     mips_addu(MIPS_REG_V0, MIPS_REG_S2, MIPS_REG_V0)

/* The AI tick's prologue. */
#define AI_TICK_WORD0       mips_addiu(MIPS_REG_SP, MIPS_REG_SP, -0x20)
#define AI_TICK_WORD1       mips_sw   (MIPS_REG_RA, 0x0C, MIPS_REG_SP)

#define OVERLAY_AI_SIZE     0x00100000u   /* the AI overlay at MHFU_AI_OVERLAY */

/* Overlay slot loop, the one big monsters run (entity+0x288 bit 17 skips the EBOOT loop):
 * $s3 = slot, $s5 = entity, $s0 = entity + 2*slot, $s1 = slot*0xC8, $s6 = entity + slot*0x40. */
#define OVL_SLOT_LOOP_WORD0 mips_lw   (MIPS_REG_V1, MHFU_ENTITY_ACTION_LIST, MIPS_REG_S5)
#define OVL_SLOT_LOOP_WORD1 mips_addiu(MIPS_REG_A0, MIPS_REG_ZERO, 2)

/* Action executor f(entity, a1 = action id, a2, a3): picks the clip for every body slot at
 * once, so rewriting a1 is coherent where a per-slot write desyncs the body. It moves the
 * animation only; the attack is the move act_set picks. Its prologue: */
#define EXEC_WORD0          mips_addiu(MIPS_REG_SP, MIPS_REG_SP, -0x40)
#define EXEC_WORD1          mips_sw   (MIPS_REG_RA, 0x2C, MIPS_REG_SP)

/* --- big-monster predicate ------------------------------------------------------------ */

extern "C" int mhfu_entity_is_bigmonster(uint32_t entity_ptr)
{
    /* A species allowlist; the quest's target list would be exact. */
    if (!entity_ptr) return 0;
    uint8_t monster_type = mhfu_entity_monster_type(entity_ptr);
    if (monster_type == MHFU_MONSTER_TIGREX || monster_type == MHFU_MONSTER_GIADROME) return 1;
    return 0;
}

/* --- per-species (vt8_input -> ptr) cache -----------------------------------------------
 * Tigrex's vt[8] returns a per-run pointer for a stable input. The cache replays the last
 * pointer seen for an input, so a mod can force an action without calling vt[8] (which has
 * VFPU and RNG side effects). 96 entries cover the 54 inputs Tigrex uses. */
#define ACT_CACHE_PER_SPECIES 96

typedef struct { uint16_t input; uint16_t _pad; uint32_t ptr; } act_cache_entry_t;

static act_cache_entry_t g_act_cache[4][ACT_CACHE_PER_SPECIES];
static int               g_act_cache_count[4];

static int species_cache_index(uint8_t type)
{
    switch (type) {
        case MHFU_MONSTER_POPO:     return 0;
        case MHFU_MONSTER_ANTEKA:   return 1;
        case MHFU_MONSTER_TIGREX:   return 2;
        case MHFU_MONSTER_GIADROME: return 3;
        default:           return -1;
    }
}

static void ai_cache_remember(uint8_t type, uint16_t input, uint32_t ptr)
{
    if (ptr == 0) return;          /* the picker chose nothing */
    int species_index = species_cache_index(type);
    if (species_index < 0) return;
    for (int entry_index = 0; entry_index < g_act_cache_count[species_index]; entry_index++) {
        if (g_act_cache[species_index][entry_index].input == input) {
            g_act_cache[species_index][entry_index].ptr = ptr;
            return;
        }
    }
    if (g_act_cache_count[species_index] >= ACT_CACHE_PER_SPECIES) return;   /* full: drop */
    g_act_cache[species_index][g_act_cache_count[species_index]].input = input;
    g_act_cache[species_index][g_act_cache_count[species_index]].ptr   = ptr;
    g_act_cache_count[species_index]++;
}

extern "C" uint32_t mhfu_ai_action_ptr_for(uint8_t monster_type, uint16_t input)
{
    int species_index = species_cache_index(monster_type);
    if (species_index < 0) return 0;
    for (int entry_index = 0; entry_index < g_act_cache_count[species_index]; entry_index++) {
        const act_cache_entry_t &entry = g_act_cache[species_index][entry_index];
        if (entry.input == input) return entry.ptr;
    }
    return 0;
}

/* --- dispatchers: each copies its event's handlers and calls them through its type ------ */

/* The slot the loop is processing, for ctx.slot of the picker events; 0 until a
 * slot_picked subscriber hooks the loop. */
static volatile uint8_t g_current_slot = 0;

static uint8_t slot_dispatch(uint32_t entity, uint32_t slot)
{
    uint8_t original_slot = (uint8_t)slot;
    g_current_slot = original_slot;
    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_SLOT_PICKED, handlers);
    if (handler_count == 0 || !mhfu_entity_is_bigmonster(entity)) return original_slot;

    mhfu_bigmonster_slot_picked_ctx_t ctx;
    ctx.entity_ptr    = entity;
    ctx.monster_type  = mhfu_entity_monster_type(entity);
    ctx.original_slot = original_slot;
    ctx.action_count  = *(volatile uint16_t *)(entity + MHFU_ENTITY_SLOT_COUNT);

    uint8_t chosen_slot = original_slot;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        chosen_slot = ((mhfu_bigmonster_slot_picked_cb_t)handlers[handler_index].callback)(
            &ctx, chosen_slot);
    if (ctx.action_count == 0) return original_slot;
    /* the loop bound */
    if (chosen_slot >= ctx.action_count) chosen_slot = (uint8_t)(ctx.action_count - 1);
    g_current_slot = chosen_slot;
    return chosen_slot;
}

/* EBOOT loop: the new slot and $s0 derived from it; the displaced words recompute $v0. */
static void slot_pre(mhfu_regs_t *regs)
{
    uint32_t new_slot = slot_dispatch(regs->s2, regs->s1);
    if (new_slot == regs->s1) return;
    regs->s1 = new_slot;
    regs->s0 = regs->s2 + 2 * new_slot;
}

static void ovl_slot_pre(mhfu_regs_t *regs)
{
    uint32_t new_slot = slot_dispatch(regs->s5, regs->s3);
    if (new_slot == regs->s3) return;
    regs->s3 = new_slot;
    regs->s1 = new_slot * 0xC8;
    regs->s0 = regs->s5 + 2 * new_slot;
    regs->s6 = regs->s5 + new_slot * 0x40;
}

/* Before vt[8]: the input it reads (low 16 bits). */
static void picker_pre(mhfu_regs_t *regs)
{
    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_ACTION_INPUT, handlers);
    if (handler_count == 0 || !mhfu_entity_is_bigmonster(regs->a0)) return;

    mhfu_bigmonster_action_input_ctx_t ctx;
    ctx.entity_ptr   = regs->a0;
    ctx.monster_type = mhfu_entity_monster_type(regs->a0);
    ctx.slot         = g_current_slot;
    ctx.vt8_input    = (uint16_t)regs->a1;

    uint16_t input = ctx.vt8_input;
    for (int handler_index = 0; handler_index < handler_count; handler_index++) {
        input = ((mhfu_bigmonster_action_input_cb_t)handlers[handler_index].callback)(&ctx, input);
        ctx.vt8_input = input;
    }
    if (input != (uint16_t)regs->a1) regs->a1 = input;
}

/* After vt[8]: caches the pair, then threads the picker's result through the chain. */
static void picker_post(mhfu_regs_t *regs)
{
    if (!mhfu_entity_is_bigmonster(regs->a0)) return;
    uint8_t  type  = mhfu_entity_monster_type(regs->a0);
    uint16_t input = (uint16_t)regs->a1;
    ai_cache_remember(type, input, regs->v0);   /* with or without subscribers */

    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_ACTION_DECIDED, handlers);
    if (handler_count == 0) return;

    mhfu_bigmonster_action_decided_ctx_t ctx;
    ctx.entity_ptr   = regs->a0;
    ctx.monster_type = type;
    ctx.slot         = g_current_slot;
    ctx.vt8_input    = input;

    uint32_t action_ptr = regs->v0;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        action_ptr = ((mhfu_bigmonster_action_decided_cb_t)handlers[handler_index].callback)(
            &ctx, action_ptr);
    regs->v0 = action_ptr;
}

/* The executor's entry: the action id in $a1. */
static void action_pre(mhfu_regs_t *regs)
{
    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_ACTION, handlers);
    /* the executor is shared */
    if (handler_count == 0 || !mhfu_entity_is_bigmonster(regs->a0)) return;

    mhfu_bigmonster_action_ctx_t ctx;
    ctx.entity_ptr   = regs->a0;
    ctx.monster_type = mhfu_entity_monster_type(regs->a0);
    ctx.action_id    = (uint16_t)regs->a1;

    uint32_t action_id = regs->a1;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        action_id = ((mhfu_bigmonster_action_cb_t)handlers[handler_index].callback)(&ctx, action_id);
    regs->a1 = action_id;
}

/* The AI tick's entry, every frame. */
static void step_pre(mhfu_regs_t *regs)
{
    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_AI_STEP, handlers);
    if (handler_count == 0 || !mhfu_entity_is_bigmonster(regs->a0)) return;

    mhfu_bigmonster_ai_step_ctx_t ctx;
    ctx.entity_ptr   = regs->a0;
    ctx.monster_type = mhfu_entity_monster_type(regs->a0);
    ctx._pad[0] = ctx._pad[1] = ctx._pad[2] = 0;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        ((mhfu_bigmonster_ai_step_cb_t)handlers[handler_index].callback)(&ctx);
}

/* --- overlay hooks ----------------------------------------------------------------------
 * A section roam reloads the overlay, which wipes our patches; its bytes are JIT-cold right
 * after the copy, so they are (re)patched from the loader's postfix. */

/* BADARG (neither the original words nor our J) is logged once by the hook layer. */
static void patch_overlay(uint32_t addr, uint32_t word0, uint32_t word1, mhfu_wrap_fn pre)
{
    mhfu_hook_rc_t status = mhfu_hook_detour_now(addr, word0, word1, pre, OWNER);
    if (status != MHFU_HOOK_OK && status != MHFU_HOOK_BADARG)
        mhfu_log("[ai] overlay patch @0x%08lx: rc=%d", (unsigned long)addr, (int)status);
}

/* The core's chunk listeners (mhfu_ai_on_chunk). */
#define CHUNK_LISTENERS 4
static mhfu_chunk_fn g_chunk[CHUNK_LISTENERS];

/* Postfix on the loader's call into the chunk decrypt (a1 buffer, a2 bytes), for every DATA.BIN
 * chunk read: the chunk listeners see each; the AI part acts only while the executor holds its
 * original prologue, i.e. on a fresh overlay. */
static void overlay_post(mhfu_regs_t *regs)
{
    for (int listener_index = 0;
         listener_index < CHUNK_LISTENERS && g_chunk[listener_index]; listener_index++)
        g_chunk[listener_index](regs->a1, regs->a2);
    if (*(volatile uint32_t *)MHFU_ACTION_EXECUTOR != EXEC_WORD0) return;

    if (mhfu_event_count(MHFU_EVENT_BIGMONSTER_SLOT_PICKED))
        patch_overlay(MHFU_BIGMON_SLOT_LOOP, OVL_SLOT_LOOP_WORD0, OVL_SLOT_LOOP_WORD1,
                      ovl_slot_pre);
    if (mhfu_event_count(MHFU_EVENT_BIGMONSTER_ACTION))
        patch_overlay(MHFU_ACTION_EXECUTOR, EXEC_WORD0, EXEC_WORD1, action_pre);

    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_AI_OVERLAY_LOADED, handlers);
    mhfu_ai_overlay_loaded_ctx_t ctx;
    ctx.dest = MHFU_AI_OVERLAY;
    ctx.src  = 0;
    ctx.size = OVERLAY_AI_SIZE;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        ((mhfu_ai_overlay_loaded_cb_t)handlers[handler_index].callback)(&ctx);
}

/* Fallback for an overlay reload the postfix missed; OK and silent while our J is in place. */
static void section_repatch(const mhfu_map_section_ctx_t *ctx)
{
    (void)ctx;
    if (mhfu_event_count(MHFU_EVENT_BIGMONSTER_ACTION) == 0) return;
    mhfu_hook_detour_now(MHFU_ACTION_EXECUTOR, EXEC_WORD0, EXEC_WORD1, action_pre, OWNER);
}

/* --- installers (events.cpp calls them for an event's first subscriber) ----------------- */

static int failed(const char *what, int status)
{
    mhfu_log("[ai] %s: hook failed (rc=%d)", what, status);
    return -1;
}

extern "C" int mhfu_ai_install_overlay_loaded(void)
{
    static int s_done = 0;
    if (s_done) return 0;
    mhfu_hook_rc_t status = mhfu_hook_call(MHFU_OVERLAY_LOAD_CALL, MHFU_OVERLAY_SEGMENT_LOAD,
                                       0, overlay_post, OWNER);
    if (status != MHFU_HOOK_OK) return failed("overlay loader", status);
    s_done = 1;
    return 0;
}

extern "C" int mhfu_ai_on_chunk(mhfu_chunk_fn handler)
{
    int listener_index = 0;
    while (listener_index < CHUNK_LISTENERS && g_chunk[listener_index]
           && g_chunk[listener_index] != handler)
        listener_index++;
    if (listener_index == CHUNK_LISTENERS) return failed("chunk listeners full", MHFU_HOOK_NOSPACE);
    g_chunk[listener_index] = handler;
    return mhfu_ai_install_overlay_loaded();
}

/* The EBOOT loop is queued; the overlay loop is patched from the loader's postfix. */
extern "C" int mhfu_ai_install_slot_picked(void)
{
    mhfu_hook_rc_t status = mhfu_hook_detour(MHFU_SLOT_LOOP, SLOT_LOOP_WORD0, SLOT_LOOP_WORD1,
                                         slot_pre, OWNER);
    if (status != MHFU_HOOK_OK) return failed("slot loop", status);
    return mhfu_ai_install_overlay_loaded();
}

/* A vtable swap is a data write, so the JIT cannot miss it. */
extern "C" int mhfu_ai_install_picker(void)
{
    static uint32_t s_wrapper = 0;
    if (!s_wrapper) {
        mhfu_wrap_t wrap_spec = {};
        wrap_spec.pre  = picker_pre;
        wrap_spec.call = MHFU_ACTION_PICKER;
        wrap_spec.post = picker_post;
        wrap_spec.pc   = MHFU_ACTION_PICKER;
        s_wrapper = mhfu_wrap_build(&wrap_spec);
        if (!s_wrapper) return failed("picker wrapper", MHFU_HOOK_NOSPACE);
    }
    int hooked = 0;
    for (const auto &picker_slot : k_picker_slots) {
        mhfu_hook_rc_t status = mhfu_hook_vtable(picker_slot.slot, s_wrapper, OWNER);
        if (status == MHFU_HOOK_OK) hooked++;
        else mhfu_log("[ai] vt[8] of %s: rc=%d", picker_slot.name, (int)status);
    }
    return hooked ? 0 : -1;
}

extern "C" int mhfu_ai_install_ai_step(void)
{
    mhfu_hook_rc_t status = mhfu_hook_detour(MHFU_AI_TICK, AI_TICK_WORD0, AI_TICK_WORD1,
                                         step_pre, OWNER);
    return status == MHFU_HOOK_OK ? 0 : failed("ai tick", status);
}

/* The executor is overlay code: patched from the loader's postfix. */
extern "C" int mhfu_ai_install_action(void)
{
    if (mhfu_ai_install_overlay_loaded() != 0) return -1;
    mhfu_hook_rc_t status = mhfu_on_map_section_entered(section_repatch, 0, OWNER);
    return status == MHFU_HOOK_OK ? 0 : failed("section re-patch", status);
}

/* --- spawn, damage and death, from the registry poll ------------------------------------ */

#define MAX_POLLS 4
static void (*g_polls[MAX_POLLS])(void);
static int g_poll_count;

extern "C" int mhfu_ai_add_poll(void (*poll)(void))
{
    if (g_poll_count >= MAX_POLLS) return -1;
    g_polls[g_poll_count++] = poll;
    return 0;
}

/* Per registry slot: last HP and whether it holds a big monster, for the death edge. */
static uint16_t g_last_health[MHFU_ENTITY_REGISTRY_COUNT];
static uint8_t  g_was_big[MHFU_ENTITY_REGISTRY_COUNT];

/* Every spawn seeds the HP tracker; big monsters fan out. */
extern "C" void mhfu_ai_on_monster_spawn(int slot, uint32_t entity, uint8_t type,
                                         uint16_t health)
{
    if (slot <= 0 || slot >= MHFU_ENTITY_REGISTRY_COUNT) return;
    int is_big = mhfu_entity_is_bigmonster(entity);
    g_was_big[slot] = (uint8_t)is_big;
    g_last_health[slot] = health;
    if (!is_big) return;

    mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
    int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_SPAWN, handlers);
    mhfu_bigmonster_spawn_ctx_t ctx;
    ctx.entity_ptr   = entity;
    ctx.slot         = slot;
    ctx.monster_type = type;
    ctx._pad[0] = ctx._pad[1] = ctx._pad[2] = 0;
    ctx.initial_hp   = health;
    for (int handler_index = 0; handler_index < handler_count; handler_index++)
        ((mhfu_bigmonster_spawn_cb_t)handlers[handler_index].callback)(&ctx);
}

/* An HP drop fires on_damaged, HP reaching 0 fires on_death; the added polls run first. */
extern "C" void mhfu_ai_poll_death(void)
{
    for (int poll_index = 0; poll_index < g_poll_count; poll_index++) g_polls[poll_index]();
    int damaged_count = mhfu_event_count(MHFU_EVENT_BIGMONSTER_DAMAGED);
    int death_count   = mhfu_event_count(MHFU_EVENT_BIGMONSTER_DEATH);
    if (death_count == 0 && damaged_count == 0) return;
    for (int slot = 1; slot < MHFU_ENTITY_REGISTRY_COUNT; slot++) {
        if (!g_was_big[slot]) continue;
        uint32_t entity = mhfu_entity_at(slot);
        if (!entity) { g_was_big[slot] = 0; continue; }
        uint16_t health = mhfu_entity_hp(entity);
        uint16_t prev = g_last_health[slot];
        g_last_health[slot] = health;

        /* Before the death edge, so the killing blow is also damage; a rise never fires. */
        if (damaged_count != 0 && health < prev) {
            mhfu_bigmonster_damaged_ctx_t damaged_ctx;
            damaged_ctx.entity_ptr   = entity;
            damaged_ctx.slot         = slot;
            damaged_ctx.monster_type = mhfu_entity_monster_type(entity);
            damaged_ctx._pad[0] = damaged_ctx._pad[1] = damaged_ctx._pad[2] = 0;
            damaged_ctx.hp       = health;
            damaged_ctx.prev_hp  = prev;
            damaged_ctx.amount   = (uint16_t)(prev - health);
            damaged_ctx._pad2    = 0;
            mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
            int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_DAMAGED, handlers);
            for (int handler_index = 0; handler_index < handler_count; handler_index++)
                ((mhfu_bigmonster_damaged_cb_t)handlers[handler_index].callback)(&damaged_ctx);
        }

        if (death_count != 0 && prev > 0 && health == 0) {
            mhfu_bigmonster_death_ctx_t death_ctx;
            death_ctx.entity_ptr   = entity;
            death_ctx.slot         = slot;
            death_ctx.monster_type = mhfu_entity_monster_type(entity);
            death_ctx._pad[0] = death_ctx._pad[1] = death_ctx._pad[2] = 0;
            mhfu_handler_t handlers[MHFU_EVENT_MAX_HANDLERS];
            int handler_count = mhfu_event_handlers(MHFU_EVENT_BIGMONSTER_DEATH, handlers);
            for (int handler_index = 0; handler_index < handler_count; handler_index++)
                ((mhfu_bigmonster_death_cb_t)handlers[handler_index].callback)(&death_ctx);
            g_was_big[slot] = 0;     /* one-shot: no refire on respawn */
        }
    }
}
