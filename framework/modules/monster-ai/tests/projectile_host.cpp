/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The game for projectile.cpp on the host: its tables by projectile kind, whose cases are their own
 * addresses, a monster, a floor, and what the code asks the game for. */
#include <stdint.h>
#include <string.h>

#include "mhfu/projectile.h"

static const uint32_t OWNER = 0x09000000u; /* noaddr */
static uint8_t g_owner[0x400];
static float g_floor;
static const float POSE[] = {0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0}; /* a quarter turn to the left */
static const uint32_t POSE_AT = 0x300, CLIP = MHFU_ENTITY_CLIP_BLOCKS;
static uint32_t g_calls[16][5];
static float g_places[16][3];
static const mhfu_projectile_node_t *g_node;
static int g_call_count;
static const uint32_t CAMERA_AT = 0x340, FACING = 0xC80;
static const float CAMERA[] = {0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0}; /* looks along x */
static struct { uint32_t model, textures, color, blend, mesh; float place[16]; } g_draws[16];
static int g_draw_count;
static const uint32_t LIST = 0x09100000u; /* noaddr */
static uint32_t g_list_end;
static uint32_t g_list[64]; /* the commands, a drawn mesh as 0 */

extern "C" {
/* declared first, or a const has no linkage */
extern const char mhfu_projectile_init_case[1], mhfu_projectile_spin_case[1], mhfu_projectile_motion_case[1],
    mhfu_projectile_land_case[1], mhfu_projectile_draw_case[1], mhfu_projectile_impact_case[1];
const char mhfu_projectile_init_case[1] = {}, mhfu_projectile_spin_case[1] = {}, mhfu_projectile_motion_case[1] = {},
           mhfu_projectile_land_case[1] = {}, mhfu_projectile_draw_case[1] = {}, mhfu_projectile_impact_case[1] = {};

uint32_t mhfu_mem_read_u32(uint32_t address)
{
    uint32_t word = address;
    if (address == MHFU_CAM_FACING_PTR) return OWNER + CAMERA_AT - FACING;
    if (address - OWNER < sizeof(g_owner)) memcpy(&word, g_owner + (address - OWNER), sizeof(word));
    return word;
}
float mhfu_mem_read_f32(uint32_t address)
{
    float real;
    memcpy(&real, g_owner + (address - OWNER), sizeof(real));
    return real;
}
uint16_t mhfu_mem_read_u16(uint32_t) { return 0; }
uint8_t  mhfu_mem_read_u8(uint32_t) { return 0; }
void     mhfu_mem_write_u32(uint32_t, uint32_t) {}
void    *mhfu_host_at(uint32_t address)
{
    if (address == MHFU_GE_LIST_PTR) return &g_list_end;
    if (address - LIST < sizeof(g_list)) return g_list + (address - LIST) / 4;
    return g_owner + (address - OWNER);
}

float mhfu_call_f32(uint32_t, uint32_t, uint32_t) { return g_floor; }

/* the function, then the child's variant, kind and place; a drawn mesh goes to g_draws */
uint32_t mhfu_call(uint32_t address, uint32_t, uint32_t model, uint32_t kind, uint32_t variant, uint32_t place,
                   uint32_t blend, uint32_t mesh)
{
    if (address == MHFU_BONE_POSE) return OWNER + POSE_AT;
    if (address == MHFU_PROJECTILE_DRAW_MESH) {
        auto &draw = g_draws[g_draw_count++ % 16];
        g_list[(g_list_end - LIST) / 4] = 0;
        g_list_end += 4;
        draw.model = model; draw.textures = kind; draw.color = place; draw.blend = blend; draw.mesh = mesh;
        /* the matrix is on this stack: the high half of its address is that of ours */
        const uintptr_t high = (uintptr_t)&address & ~(uintptr_t)0xFFFFFFFFu;
        memcpy(draw.place, (const void *)(high | variant), sizeof(draw.place));
        return 0;
    }
    memcpy(g_places[g_call_count % 16], &g_node->position, sizeof(g_places[0]));
    uint32_t *row = g_calls[g_call_count++ % 16];
    row[0] = address; row[1] = variant; row[2] = kind; row[3] = place;
    return 0;
}

void host_reset(const mhfu_projectile_node_t *node, float floor, float x, float y, float z, float size)
{
    const float place[] = {x, y, z};
    memset(g_calls, 0, sizeof(g_calls));
    g_call_count = g_draw_count = 0;
    g_list_end = LIST;
    g_node = node;
    g_floor = floor;
    memcpy(g_owner + POSE_AT, POSE, sizeof(POSE));
    memcpy(g_owner + CAMERA_AT, CAMERA, sizeof(CAMERA));
    memcpy(g_owner + MHFU_ENTITY_POSITION, place, sizeof(place));
    memcpy(g_owner + MHFU_ENTITY_RENDER_SCALE, &size, sizeof(size));
}
void host_clip(uint32_t node, float cursor)
{
    memcpy(g_owner + CLIP + MHFU_CLIP_BLOCK_NODE, &node, sizeof(node));
    memcpy(g_owner + CLIP + MHFU_CLIP_BLOCK_PHASE, &cursor, sizeof(cursor));
}
int host_commands(void) { return (g_list_end - LIST) / 4; }
uint32_t host_command(int index) { return g_list[index]; }
int host_calls(void) { return g_call_count; }
float host_place(int index, int axis) { return g_places[index][axis]; }
int host_draws(void) { const int count = g_draw_count; g_draw_count = 0; return count; }
const void *host_draw(int index) { return &g_draws[index]; }
uint32_t host_call(int index, int field) { return g_calls[index][field]; }
}
