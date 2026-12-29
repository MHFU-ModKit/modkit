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
static uint32_t g_calls[8][5];
static int g_call_count;

extern "C" {
/* declared first, or a const has no linkage */
extern const char mhfu_projectile_motion_case[1], mhfu_projectile_land_case[1],
    mhfu_projectile_draw_case[1], mhfu_projectile_impact_case[1];
const char mhfu_projectile_motion_case[1] = {}, mhfu_projectile_land_case[1] = {},
           mhfu_projectile_draw_case[1] = {}, mhfu_projectile_impact_case[1] = {};

uint32_t mhfu_mem_read_u32(uint32_t address) { return address; }
uint16_t mhfu_mem_read_u16(uint32_t address) { return (uint16_t)((address - MHFU_PROJECTILE_KIND_MESH) / 2); }
uint8_t  mhfu_mem_read_u8(uint32_t) { return 0; }
void     mhfu_mem_write_u32(uint32_t, uint32_t) {}
void    *mhfu_host_at(uint32_t address) { return g_owner + (address - OWNER); }

float mhfu_call_f32(uint32_t, uint32_t, uint32_t) { return g_floor; }

/* the function, then the variant the node has or the child gets, the child's kind and place */
uint32_t mhfu_call(uint32_t address, uint32_t, uint32_t, uint32_t kind, uint32_t variant, uint32_t place,
                   uint32_t, uint32_t)
{
    uint32_t *row = g_calls[g_call_count++ % 8];
    row[0] = address; row[1] = variant; row[2] = kind; row[3] = place;
    return 0;
}

void host_reset(float floor, float x, float y, float z, float size)
{
    const float place[] = {x, y, z};
    memset(g_calls, 0, sizeof(g_calls));
    g_call_count = 0;
    g_floor = floor;
    memcpy(g_owner + MHFU_ENTITY_POSITION, place, sizeof(place));
    memcpy(g_owner + MHFU_ENTITY_RENDER_SCALE, &size, sizeof(size));
}
int host_calls(void) { return g_call_count; }
uint32_t host_call(int index, int field) { return g_calls[index][field]; }
}
