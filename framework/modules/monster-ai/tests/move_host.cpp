/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The game for move.cpp and monster_events.cpp on the host: game memory is one array, the engine
 * calls and raised events are recorded, and em_vhook's reaction replacement is modelled. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "mhfu/em_vhook.h"
#include "mhfu/move.h"
#include "mhfu/monster_events.h"
#include "addresses.gen.h"

#define BASE 0x09000000u   /* the fake game memory; noaddr */
#define NODE_VTABLE 0x1234u
#define SIZE 0x4000u

static uint8_t g_mem[SIZE];
static uint8_t g_player[0x300];  /* the hunter, at MHFU_PLAYER_ENTITY */
static mhfu_em_step_fn g_step;
static uint32_t g_calls[64][5];
static int g_call_count;
static int g_lands = 1;          /* enter-action writes the pair cells */
static float g_clip_end = 228;   /* what the executor installs on every part */
static int g_blend;              /* blend frames the executor installs (CLIP_BLOCK.BLEND) */

/* own_species.cpp's answer, for the claimed number as in addresses */
extern "C" int mhfu_own_species_family(int number)
{
    return number == MHFU_OWN_SPECIES ? MHFU_OWN_SPECIES_FAMILY : number;
}

/* BREAK_TABLE, where the game has it */
static uint8_t g_breaks[MHFU_BREAK_TABLE_COUNT * MHFU_BREAK_ROW_SIZE];

static uint8_t *to_host(uint32_t address, uint32_t size)
{
    if (address >= MHFU_BREAK_TABLE && address + size <= MHFU_BREAK_TABLE + sizeof(g_breaks))
        return g_breaks + (address - MHFU_BREAK_TABLE);
    if (address >= MHFU_PLAYER_ENTITY && address + size <= MHFU_PLAYER_ENTITY + sizeof(g_player))
        return g_player + (address - MHFU_PLAYER_ENTITY);
    return (address >= BASE && address + size <= BASE + SIZE) ? g_mem + (address - BASE) : 0;
}

static void record(uint32_t kind, uint32_t first, uint32_t second, uint32_t third, uint32_t fourth)
{
    if (g_call_count < 64) {
        uint32_t *row = g_calls[g_call_count++];
        row[0] = kind; row[1] = first; row[2] = second; row[3] = third; row[4] = fourth;
    }
}

extern "C" {
uint8_t  mhfu_mem_read_u8(uint32_t address)  { uint8_t *cell = to_host(address, 1); return cell ? *cell : 0; }
uint16_t mhfu_mem_read_u16(uint32_t address) { uint16_t value = 0; uint8_t *cell = to_host(address, 2); if (cell) memcpy(&value, cell, 2); return value; }
uint32_t mhfu_mem_read_u32(uint32_t address) { uint32_t value = 0; uint8_t *cell = to_host(address, 4); if (cell) memcpy(&value, cell, 4); return value; }
float    mhfu_mem_read_f32(uint32_t address) { float value = 0; uint8_t *cell = to_host(address, 4); if (cell) memcpy(&value, cell, 4); return value; }
void     mhfu_mem_write_f32(uint32_t address, float value) { uint8_t *cell = to_host(address, 4); if (cell) memcpy(cell, &value, 4); }
void     mhfu_mem_write_u8(uint32_t address, uint8_t value) { uint8_t *cell = to_host(address, 1); if (cell) *cell = value; }
void     mhfu_mem_write_u16(uint32_t address, uint16_t value) { uint8_t *cell = to_host(address, 2); if (cell) memcpy(cell, &value, 2); }
void    *mhfu_host_at(uint32_t address) { return to_host(address, 4); }
int      mhfu_mem_valid(uint32_t address) { return to_host(address, 4) != 0; }   /* here: mapped */
void mhfu_log(const char *, ...) {}
int  mhfu_em_installed(void) { return 1; }
static int g_cut;
int  mhfu_em_cut_waits(uint32_t) { return g_cut; }
void host_cut(int waits) { g_cut = waits; }
void mhfu_em_step(mhfu_em_step_fn callback) { g_step = callback; }

/* em_vhook's successor choke point: the test hands the move player `g_chains` successors */
static mhfu_move_t g_chain_move;
static mhfu_steer_spec_t g_chain_spec;
static int g_chains;
static mhfu_steer_settle_t g_settle;
int mhfu_em_chain(uint32_t, int, mhfu_move_t *move, const mhfu_steer_spec_t **steer,
                  mhfu_steer_settle_t *settle)
{
    if (g_chains <= 0) return 0;
    g_chains--;
    *move = g_chain_move;
    *steer = &g_chain_spec;
    *settle = g_settle;
    return 1;
}
void host_settle(int units, int slide_x, int slide_z)
{
    g_settle = {(int16_t)units, {(int16_t)slide_x, (int16_t)slide_z}};
}
void host_chain(const mhfu_move_t *move, const mhfu_steer_spec_t *spec, int times)
{
    g_chain_move = *move;
    g_chain_spec = *spec;
    g_chains = times;
}
void mhfu_em_mute_events(uint32_t entity) { record('M', entity, 0, 0, 0); }

/* em_vhook's reaction entry, as its slot-32 stub applies it (tests/test_em_vhook_stubs.py runs
 * the stub itself) */
static uint32_t g_react[7], g_react_hits, g_react_last;
void mhfu_em_react(uint32_t entity, uint8_t main_state, uint32_t sub_mask, uint16_t gate, uint8_t parts, uint8_t to_main,
                   uint8_t to_sub)
{
    g_react[0] = entity; g_react[1] = main_state; g_react[2] = sub_mask; g_react[3] = gate;
    g_react[4] = to_main; g_react[5] = to_sub; g_react[6] = parts;
}
uint32_t mhfu_em_react_hits(uint32_t *last) { if (last) *last = g_react_last; return g_react_hits; }

static uint32_t g_usec = 1000;
uint32_t mhfu_host_usec(void) { return g_usec += 33; }

static mhfu_monster_event_ctx_t g_raised[64];
static int g_raised_count;
void mhfu_event_fire(mhfu_event_id_t id, const void *ctx)
{
    (void)id;
    if (g_raised_count < 64) memcpy(&g_raised[g_raised_count++], ctx, sizeof(mhfu_monster_event_ctx_t));
}

/* the engine: what the test arranged happens, and every call is kept */
void mhfu_host_enter(uint32_t entity, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    record('E', entity, main_state, sub_state, mode);
    uint8_t *cell = to_host(entity + MHFU_ENTITY_MAIN_STATE, 2);
    if (g_lands && cell) { cell[0] = (uint8_t)main_state; cell[1] = (uint8_t)sub_state; }
}
/* the executor: every part's clip at cursor `start`, held for the blend as CLIP_SET does */
void mhfu_host_execute(uint32_t entity, uint32_t entry, uint32_t blend, uint32_t start)
{
    record('X', entity, entry, blend, start);
    for (uint32_t block_index = 0; block_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; block_index++) {
        uint32_t block = entity + MHFU_ENTITY_CLIP_BLOCKS + block_index * MHFU_CLIP_BLOCK_SIZE;
        uint32_t node = 0x5000u + entry;
        float phase = (float)start;
        int32_t held = blend ? abs((int32_t)blend) >> 1 : g_blend;
        int32_t counter = held ? held + 1 : 0;
        uint16_t playing = 1;
        memcpy(to_host(block + MHFU_CLIP_BLOCK_NODE, 4), &node, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_END, 4), &g_clip_end, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_PHASE, 4), &phase, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_BLEND, 4), &counter, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_FLAGS, 2), &playing, 2);
    }
}
/* a node: in the game memory, owner entity, live with the test's vtable */
uint32_t mhfu_host_spawn(uint32_t spawner, uint32_t entity, uint32_t id)
{
    record('S', spawner, entity, id, 0);
    uint32_t node = BASE + 0x3000u + 0x100u * (id & 7u);
    uint32_t vtable_word = NODE_VTABLE;
    uint8_t active = 2;
    memcpy(to_host(node, 4), &vtable_word, 4);
    memcpy(to_host(node + MHFU_ATTACK_NODE_OWNER, 4), &entity, 4);
    memcpy(to_host(node + MHFU_ATTACK_NODE_STATE, 1), &active, 1);
    return node;
}
void mhfu_host_project(uint32_t entity, uint32_t bone, uint32_t kind, uint32_t variant, uint32_t pitch,
                       uint32_t yaw)
{
    uint16_t facing;
    memcpy(&facing, to_host(entity + MHFU_ENTITY_YAW, 2), 2);
    record('P', entity, bone, kind | variant << 8, pitch << 16 | ((facing + yaw) & 0xFFFF));
}
void mhfu_host_flame(uint32_t entity, uint32_t bone, uint32_t kind) { record('F', entity, bone, kind, 0); }
void mhfu_host_end(uint32_t node, uint32_t vtable)
{
    record('K', node, vtable, 0, 0);
    uint8_t ended = 0;
    memcpy(to_host(node + MHFU_ATTACK_NODE_STATE, 1), &ended, 1);
}

/* the engine's reaction entering (main, sub) mode 2, through the replacement when it matches */
void host_react_enter(uint32_t entity, uint32_t main_state, uint32_t sub_state)
{
    uint8_t *gate = to_host(entity + (g_react[3] & 0x7FF), 1);
    if (g_react[0] == entity && main_state == g_react[1] && sub_state < 32 && (g_react[2] >> sub_state) & 1 && gate
        && (*gate & g_react[6])) {
        g_react_hits++;
        g_react_last = (2u << 16) | (main_state << 8) | sub_state;
        main_state = g_react[4];
        sub_state = g_react[5];
    }
    mhfu_host_enter(entity, main_state, sub_state, 2);
}
int host_raised(mhfu_monster_event_ctx_t *out)
{
    memcpy(out, g_raised, sizeof(g_raised));
    int count = g_raised_count;
    g_raised_count = 0;
    return count;
}

/* row row_index of BREAK_TABLE: the species' part breaks at its count-th flinch, setting bit id */
void host_break_row(int row_index, uint8_t species, uint8_t part, uint8_t count, uint16_t id)
{
    uint8_t *row = g_breaks + (unsigned)row_index * MHFU_BREAK_ROW_SIZE;
    row[MHFU_BREAK_ROW_SPECIES] = species;
    row[MHFU_BREAK_ROW_PART] = part;
    row[MHFU_BREAK_ROW_COUNT] = count;
    memcpy(row + MHFU_BREAK_ROW_BREAK_ID, &id, 2);
}
uint8_t *host_mem(void) { return g_mem; }
uint8_t *host_hunter(void) { return g_player; }
void     host_set(int lands, float clip_end)
{
    memset(g_breaks, 0, sizeof(g_breaks));
    g_lands = lands; g_clip_end = clip_end; g_call_count = 0; g_step = 0; g_raised_count = 0; g_cut = 0;
    g_blend = 0; g_chains = 0;
    memset(g_react, 0, sizeof(g_react));
}
void     host_blend(int frames) { g_blend = frames; }
int      host_has_step(void) { return g_step != 0; }
int      host_calls(uint32_t *out) { memcpy(out, g_calls, sizeof(g_calls)); int count = g_call_count; g_call_count = 0; return count; }
uint32_t host_frame(uint32_t entity) { return g_step ? g_step(entity) : 0xFFFFFFFFu; }
}
