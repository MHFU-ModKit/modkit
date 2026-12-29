/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* How a port's own projectile kinds fly and end (mhfu/projectile.h). */
#include "mhfu/projectile.h"

#include <stddef.h>

#include "mhfu/call.h"
#include "mhfu/memory.h"
#include "mhfu/steer.h"

typedef mhfu_projectile_node_t node_t;
typedef mhfu_own_projectile_t own_t;
typedef mhfu_projectile_splash_t splash_t;

#define AT(type, field, name) static_assert(offsetof(type, field) == MHFU_##name, #name)
AT(node_t, kind, PROJECTILE_NODE_KIND);
AT(node_t, owner, PROJECTILE_NODE_OWNER);
AT(node_t, alive, PROJECTILE_NODE_ALIVE);
AT(node_t, set_index, PROJECTILE_NODE_SET_INDEX);
AT(node_t, volumes, PROJECTILE_NODE_VOLUMES);
AT(node_t, position, PROJECTILE_NODE_POSITION);
AT(node_t, before, PROJECTILE_NODE_BEFORE);
AT(node_t, state, PROJECTILE_NODE_STATE);
AT(node_t, variant, PROJECTILE_NODE_VARIANT);
AT(node_t, yaw, PROJECTILE_NODE_YAW);
AT(node_t, velocity, PROJECTILE_NODE_VELOCITY);
AT(node_t, clock, PROJECTILE_NODE_CLOCK);
AT(node_t, scale, PROJECTILE_NODE_SCALE);
AT(splash_t, end, PROJECTILE_SPLASH_END);
static_assert(sizeof(splash_t) == MHFU_PROJECTILE_SPLASH_SIZE, "PROJECTILE_SPLASH");
AT(own_t, life, OWN_PROJECTILE_LIFE);
AT(own_t, swings, OWN_PROJECTILE_SWINGS);
AT(own_t, splashes, OWN_PROJECTILE_SPLASHES);
static_assert(sizeof(own_t) == MHFU_OWN_PROJECTILE_SIZE, "OWN_PROJECTILE");

/* PROJECTILE_NODE.VARIANT: 0, a splash each, a swing each */
static const uint32_t SPLASHES = MHFU_OWN_PROJECTILE_SPLASHES_COUNT;
static const uint32_t PLAIN = 17; /* the game's kind that only flies and falls */
static const uint32_t WHITE = 0x00FFFFFFu;
static const int FADES = 12;      /* the frames it goes out over, as MHP3rd's orbs */
static const uint32_t STEP_SHADOW = 1, STEP_NOTHING = 2;

#ifndef MHFU_HOST
#define MEMORY(address) ((const void *)(uintptr_t)(address))
#else
extern "C" const void *mhfu_host_at(uint32_t address);
#define MEMORY(address) mhfu_host_at(address)
#endif

static const own_t *g_own;

static uint32_t case_of(uint32_t cases, uint32_t kind) { return mhfu_mem_read_u32(cases + 4 * kind); }

/* only a row a record names leads here */
static const own_t *own_of(const node_t *node)
{
    const own_t *own = g_own;
    for (const own_t *last = own + MHFU_OWN_PROJECTILES - 1; own < last && own->kind != node->kind;) own++;
    return own;
}

static uint32_t gone(node_t *node)
{
    node->alive = 0;
    node->state = MHFU_PROJECTILE_ENDS;
    return MHFU_PROJECTILE_MOTION_END;
}

uint32_t mhfu_projectile_motion(node_t *node)
{
    const own_t *own = own_of(node);
    const int clock = node->clock;
    const uint32_t variant = node->variant;
    if (variant - 1 < SPLASHES) { /* it grows, hits nobody and goes nowhere */
        const splash_t *splash = &own->splashes[variant - 1];
        if (clock >= splash->frames) return gone(node);
        const float size = splash->start + (splash->end - splash->start) * (float)clock / (float)splash->frames;
        node->scale.x = node->scale.y = node->scale.z = size;
        node->alive = 0;
        return MHFU_PROJECTILE_MOTION_END;
    }
    if (own->life && clock > own->life) return gone(node);
    if (clock <= 1 && own->height != 0) {
        const mhfu_vec3_t *place = (const mhfu_vec3_t *)MEMORY(node->owner + MHFU_ENTITY_POSITION);
        const float *size = (const float *)MEMORY(node->owner + MHFU_ENTITY_RENDER_SCALE);
        node->position = *place;
        node->position.y += own->height * *size;
        node->before = node->position;
    }
    if (variant && clock <= 1) { /* the record is that of the kind alone */
        const uint8_t alive = node->alive;
        node->variant = 0;
        mhfu_call(MHFU_PROJECTILE_PICK_RECORD, (uint32_t)(uintptr_t)node, node->owner);
        node->volumes = mhfu_mem_read_u32(MHFU_PROJECTILE_SETS + 4 * node->set_index);
        node->variant = (uint8_t)variant;
        node->alive = alive;
    } else if (variant) {
        /* a half wave from its second frame on, whose last step it keeps, as MHP3rd's orbs go */
        const int frames = own->swing_frames, at = clock > frames ? frames + 1 : clock;
        float sine, cosine;
        mhfu_steer_sincos((uint16_t)((2 * at - 3) * (MHFU_STEER_TURN / 4) / frames), &sine, &cosine);
        const float left = cosine * own->swings[variant - SPLASHES - 1];
        mhfu_steer_sincos((uint16_t)node->yaw, &sine, &cosine);
        node->position.x += left * cosine;
        node->position.z -= left * sine;
    }
    return case_of(MHFU_PROJECTILE_MOTION_CASES, PLAIN);
}

uint32_t mhfu_projectile_land(node_t *node)
{
    const own_t *own = own_of(node);
    if (node->variant - 1u >= SPLASHES) {
        const float hover = own->hover;
        if (hover == 0) return case_of(MHFU_PROJECTILE_LAND_CASES, PLAIN);
        const float floor = mhfu_call_f32(MHFU_FLOOR_HEIGHT, mhfu_mem_read_u32(MHFU_HIT_MANAGER),
                                          (uint32_t)(uintptr_t)&node->position);
        if (node->before.y <= floor) return case_of(MHFU_PROJECTILE_LAND_CASES, PLAIN); /* a rise */
        if (node->position.y < floor + hover) node->position.y = floor + hover;
    }
    return MHFU_PROJECTILE_LAND_END;
}

uint64_t mhfu_projectile_draw(const node_t *node, uint32_t *step, uint32_t *color)
{
    if (*step == STEP_SHADOW) *step = STEP_NOTHING; /* it would stay on the ground */
    const own_t *own = own_of(node);
    uint32_t mesh, frames = own->life;
    if (node->variant - 1u < SPLASHES) {
        mesh = own->splashes[node->variant - 1].mesh;
        frames = node->clock ? own->splashes[node->variant - 1].frames : 0; /* no size yet */
    } else {
        mesh = mhfu_mem_read_u16(MHFU_PROJECTILE_KIND_MESH + 2 * node->kind);
        if (!frames || node->clock < (int)frames - FADES)
            return (uint64_t)mesh << 32 | case_of(MHFU_PROJECTILE_DRAW_CASES, own->look);
    }
    int left = (int)frames - node->clock;
    if (left < 0) left = 0;
    if (left > FADES) left = FADES;
    *color = (uint32_t)left * (0xFF / FADES) << 24 | WHITE;
    return (uint64_t)mesh << 32 | MHFU_PROJECTILE_DRAW_COLORED;
}

uint32_t mhfu_projectile_impact(node_t *node, uint32_t place)
{
    const own_t *own = own_of(node);
    for (uint32_t index = 0; index < MHFU_OWN_PROJECTILE_SPLASHES_COUNT && own->splashes[index].frames; index++)
        mhfu_call(MHFU_PROJECTILE_CHILD, (uint32_t)(uintptr_t)node, node->owner, node->kind, index + 1, place, 0,
                  node->yaw & 0xFFFF);
    node->kind = own->impact; /* the game's case asks for the number again */
    return case_of(MHFU_PROJECTILE_IMPACT_CASES, own->impact);
}

extern "C" const char mhfu_projectile_motion_case[], mhfu_projectile_land_case[],
    mhfu_projectile_draw_case[], mhfu_projectile_impact_case[];

void mhfu_projectile_own(const own_t *own, uint32_t kind)
{
    static const struct { uint32_t cases; const char *lead; } LEADS[] = {
        {MHFU_PROJECTILE_MOTION_CASES, mhfu_projectile_motion_case},
        {MHFU_PROJECTILE_LAND_CASES, mhfu_projectile_land_case},
        {MHFU_PROJECTILE_DRAW_CASES, mhfu_projectile_draw_case},
        {MHFU_PROJECTILE_IMPACT_CASES, mhfu_projectile_impact_case},
    };
    g_own = own;
    for (const auto &one : LEADS) mhfu_mem_write_u32(one.cases + 4 * kind, (uint32_t)(uintptr_t)one.lead);
}
