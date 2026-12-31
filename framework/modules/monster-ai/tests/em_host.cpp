/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The game for em_vhook.cpp's brain with the real move player on the host: the monster's memory
 * (joints from BASE + 0x4000) and the hunter's are two arrays, the engine calls are recorded. */
#include <stdint.h>
#include <string.h>
#include "addresses.gen.h"
#include "mhfu/events.h"

#define BASE 0x09000000u   /* the fake game memory; noaddr */
#define SIZE 0x8000u
#define NODE_VTABLE 0x1234u

static uint8_t g_mem[SIZE];
static uint8_t g_hunter[0x300];
static uint8_t g_quest[0x900];   /* the quest singleton, MHFU_QUEST_SINGLETON */
static uint32_t g_big_answer;       /* what mhfu_entity_is_bigmonster answers */
static int g_listed;                /* the quest's list holds the claimed number */
static uint32_t g_copy;             /* its vtable copy, 0: none claimed */
static uint32_t g_calls[64][5];
static int g_call_count;
static float g_clip_end = 100;
static uint32_t g_gate_answer;    /* what the species' own tail-cut gate answers */

/* BREAK_TABLE, where the game has it */
static uint8_t g_breaks[MHFU_BREAK_TABLE_COUNT * MHFU_BREAK_ROW_SIZE];

static uint8_t *to_host(uint32_t address, uint32_t size)
{
    if (address >= MHFU_BREAK_TABLE && address + size <= MHFU_BREAK_TABLE + sizeof(g_breaks))
        return g_breaks + (address - MHFU_BREAK_TABLE);
    if (address >= BASE && address + size <= BASE + SIZE) return g_mem + (address - BASE);
    if (address >= MHFU_QUEST_SINGLETON && address + size <= MHFU_QUEST_SINGLETON + sizeof(g_quest))
        return g_quest + (address - MHFU_QUEST_SINGLETON);
    if (address >= MHFU_PLAYER_ENTITY && address + size <= MHFU_PLAYER_ENTITY + sizeof(g_hunter))
        return g_hunter + (address - MHFU_PLAYER_ENTITY);
    return 0;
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
void     mhfu_mem_write_u32(uint32_t address, uint32_t value) { uint8_t *cell = to_host(address, 4); if (cell) memcpy(cell, &value, 4); }
void    *mhfu_host_at(uint32_t address) { return to_host(address, 4); }
int      mhfu_mem_valid(uint32_t address) { return to_host(address, 4) != 0; }   /* here: mapped */
void mhfu_log(const char *, ...) {}
uint32_t mhfu_host_usec(void) { return 0; }
void mhfu_event_fire(mhfu_event_id_t, const void *) {}
int mhfu_entity_is_bigmonster(uint32_t) { return (int)g_big_answer; }

/* own_species.cpp's answers, for the claimed number as in addresses */
int mhfu_own_species_listed(void) { return g_listed; }
int mhfu_own_species_family(int number)
{
    return number == MHFU_OWN_SPECIES ? MHFU_OWN_SPECIES_FAMILY : number;
}
uint32_t mhfu_own_species_class(uint32_t vtable)
{
    return g_copy && vtable == g_copy ? MHFU_TIGREX_VTABLE : vtable;
}
void host_own(int listed, uint32_t copy) { g_listed = listed; g_copy = copy; }

/* the quest's target group: members monsters, the first of species em_id */
void host_target(int group, uint32_t em_id, int members)
{
    uint8_t *target = g_quest + MHFU_QUEST_TARGETS + group * MHFU_QUEST_TARGET_SIZE;
    memcpy(target + MHFU_QUEST_TARGET_EM_ID, &em_id, 4);
    target[MHFU_QUEST_TARGET_COUNT] = (uint8_t)members;
}
void host_big(uint32_t answer) { g_big_answer = answer; }

void mhfu_host_enter(uint32_t entity, uint32_t main_state, uint32_t sub_state, uint32_t mode)
{
    record('E', entity, main_state, sub_state, mode);
    uint8_t *cell = to_host(entity + MHFU_ENTITY_MAIN_STATE, 2);
    if (cell) { cell[0] = (uint8_t)main_state; cell[1] = (uint8_t)sub_state; }
    if (main_state == 0 && sub_state == 2) mhfu_mem_write_u8(entity + MHFU_ENTITY_SCRIPT_WAKE, 1);   /* the hub wakes the AI script */
}
void mhfu_host_execute(uint32_t entity, uint32_t entry, uint32_t blend, uint32_t start)
{
    record('X', entity, entry, blend, start);
    for (uint32_t block_index = 0; block_index < MHFU_ENTITY_CLIP_BLOCKS_COUNT; block_index++) {
        uint32_t block = entity + MHFU_ENTITY_CLIP_BLOCKS + block_index * MHFU_CLIP_BLOCK_SIZE;
        uint32_t node = 0x5000u + entry;
        float phase = (float)start;
        uint16_t playing = 1;
        memcpy(to_host(block + MHFU_CLIP_BLOCK_NODE, 4), &node, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_END, 4), &g_clip_end, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_PHASE, 4), &phase, 4);
        memcpy(to_host(block + MHFU_CLIP_BLOCK_FLAGS, 2), &playing, 2);
    }
}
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
void mhfu_host_project(uint32_t entity, uint32_t bone, uint32_t kind, uint32_t variant, uint32_t, uint32_t)
{
    record('P', entity, bone, kind, variant);
}
void mhfu_host_flame(uint32_t entity, uint32_t bone, uint32_t kind) { record('F', entity, bone, kind, 0); }
void mhfu_host_end(uint32_t node, uint32_t vtable)
{
    record('K', node, vtable, 0, 0);
    uint8_t ended = 0;
    memcpy(to_host(node + MHFU_ATTACK_NODE_STATE, 1), &ended, 1);
}

/* the species' own tail-cut gate (OBJ_VTABLE.CUT_GATE) */
uint32_t mhfu_host_gate(uint32_t entity)
{
    record('G', entity, 0, 0, 0);
    return g_gate_answer;
}
void host_gate(uint32_t answer) { g_gate_answer = answer; }

/* the species brain: ATTACH's copy, JOINT.POSE of joint g_attach[1] into g_attach[0] */
static uint32_t g_attach[2];
void mhfu_host_brain(uint32_t entity)
{
    record('B', entity, 0, 0, 0);
    uint32_t joints = mhfu_mem_read_u32(entity + MHFU_ENTITY_JOINTS);
    uint8_t *target = to_host(joints + g_attach[0] * MHFU_JOINT_SIZE + MHFU_JOINT_POSE, 64);
    uint8_t *source = to_host(joints + g_attach[1] * MHFU_JOINT_SIZE + MHFU_JOINT_POSE, 64);
    if (target && source) memcpy(target, source, 64);
}
void host_attach(uint32_t target, uint32_t source) { g_attach[0] = target; g_attach[1] = source; }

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
uint8_t *host_hunter(void) { return g_hunter; }
void     host_reset(float clip_end)
{
    memset(g_breaks, 0, sizeof(g_breaks));
    memset(g_mem, 0, sizeof(g_mem));
    memset(g_hunter, 0, sizeof(g_hunter));
    memset(g_quest, 0, sizeof(g_quest));
    g_big_answer = 0;
    g_listed = 0;
    g_copy = 0;
    g_clip_end = clip_end;
    g_gate_answer = 1;
    g_call_count = 0;
    g_attach[0] = g_attach[1] = 0;
}
int host_calls(uint32_t *out) { memcpy(out, g_calls, sizeof(g_calls)); int count = g_call_count; g_call_count = 0; return count; }
}
