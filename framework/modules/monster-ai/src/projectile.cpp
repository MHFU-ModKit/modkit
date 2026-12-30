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
typedef mhfu_projectile_trail_t trail_t;

#define AT(type, field, name) static_assert(offsetof(type, field) == MHFU_##name, #name)
AT(node_t, kind, PROJECTILE_NODE_KIND);
AT(node_t, owner, PROJECTILE_NODE_OWNER);
AT(node_t, alive, PROJECTILE_NODE_ALIVE);
AT(node_t, record, PROJECTILE_NODE_RECORD);
AT(node_t, volumes, PROJECTILE_NODE_VOLUMES);
AT(node_t, position, PROJECTILE_NODE_POSITION);
AT(node_t, before, PROJECTILE_NODE_BEFORE);
AT(node_t, state, PROJECTILE_NODE_STATE);
AT(node_t, variant, PROJECTILE_NODE_VARIANT);
AT(node_t, yaw, PROJECTILE_NODE_YAW);
AT(node_t, velocity, PROJECTILE_NODE_VELOCITY);
AT(node_t, gravity, PROJECTILE_NODE_GRAVITY);
AT(node_t, clock, PROJECTILE_NODE_CLOCK);
AT(node_t, bone, PROJECTILE_NODE_BONE);
AT(node_t, scale, PROJECTILE_NODE_SCALE);
AT(node_t, trail, PROJECTILE_NODE_TRAIL);
static_assert(sizeof(node_t) <= MHFU_PROJECTILE_NODE_SIZE, "PROJECTILE_NODE");
AT(splash_t, end, PROJECTILE_SPLASH_END);
static_assert(MHFU_PROJECTILE_SPLASH_TINT == 0 && MHFU_PROJECTILE_SPLASH_FRAMES == 3, "splash_t.tint_frames");
static_assert(sizeof(splash_t) == MHFU_PROJECTILE_SPLASH_SIZE, "PROJECTILE_SPLASH");
static_assert(MHFU_PROJECTILE_TRAIL_TINT == 0 && MHFU_PROJECTILE_TRAIL_ALPHA == 3, "trail_t.tint_alpha");
AT(trail_t, end, PROJECTILE_TRAIL_END);
AT(trail_t, life, PROJECTILE_TRAIL_LIFE);
AT(trail_t, rides, PROJECTILE_TRAIL_RIDES);
AT(trail_t, faces, PROJECTILE_TRAIL_FACES);
static_assert(sizeof(trail_t) == MHFU_PROJECTILE_TRAIL_SIZE, "PROJECTILE_TRAIL");
AT(own_t, life, OWN_PROJECTILE_LIFE);
AT(own_t, swings, OWN_PROJECTILE_SWINGS);
AT(own_t, patterns, OWN_PROJECTILE_PATTERNS);
AT(own_t, splashes, OWN_PROJECTILE_SPLASHES);
AT(own_t, trail, OWN_PROJECTILE_TRAIL);
AT(own_t, tint, OWN_PROJECTILE_TINT);
AT(own_t, volumes, OWN_PROJECTILE_VOLUME);
static_assert(sizeof(own_t) == MHFU_OWN_PROJECTILE_SIZE, "OWN_PROJECTILE");
static_assert(sizeof(mhfu_projectile_strike_t) == MHFU_PROJECTILE_STRIKE_SIZE, "PROJECTILE_STRIKE");

/* a node's part, PROJECTILE_NODE.VARIANT within its kind: 0, a splash each, a swing or pattern each */
static const uint32_t PARTS = MHFU_OWN_PROJECTILE_PARTS, SPLASHES = MHFU_OWN_PROJECTILE_SPLASHES_COUNT;
static_assert(1 + SPLASHES + MHFU_OWN_PROJECTILE_SWINGS_COUNT == PARTS, "OWN_PROJECTILE_PARTS");
static const uint32_t PLAIN = 17; /* the game's kind that only flies and falls */
static const uint8_t ACTIVE = 2;  /* PROJECTILE_NODE.ALIVE that hits */
static const int FADES = 12;      /* the frames it goes out over, as MHP3rd's orbs */
static const uint32_t STEP_THING = 0, STEP_SHADOW = 1, STEP_NOTHING = 2;
static const int TRAIL = MHFU_PROJECTILE_NODE_TRAIL_COUNT;
static const uint32_t FACING = 0xC80; /* in the object CAM_FACING_PTR names */
static const uint32_t GE_DEPTH_MASK = 0xE7000000u; /* noaddr: the command that stops writes of the depth */
static const uint32_t ROLL = 0x9E37;  /* a golden cut of a turn: no two of a trail lie alike */

#ifndef MHFU_HOST
#define MEMORY(address) ((const void *)(uintptr_t)(address))
#else
extern "C" const void *mhfu_host_at(uint32_t address);
#define MEMORY(address) mhfu_host_at(address)
#endif

static const own_t *g_own;

static uint32_t case_of(uint32_t cases, uint32_t kind) { return mhfu_mem_read_u32(cases + 4 * kind); }

static uint32_t part_of(const node_t *node) { return node->variant % PARTS; }
static const own_t *own_of(const node_t *node) { return g_own + node->variant / PARTS; }

static uint32_t gone(node_t *node)
{
    node->alive = 0;
    node->state = MHFU_PROJECTILE_ENDS;
    return MHFU_PROJECTILE_MOTION_END;
}

static float floor_under(const node_t *node)
{
    return mhfu_call_f32(MHFU_FLOOR_HEIGHT, mhfu_mem_read_u32(MHFU_HIT_MANAGER), (uint32_t)(uintptr_t)&node->position);
}

static void child(node_t *node, uint32_t part, uint32_t place)
{
    mhfu_call(MHFU_PROJECTILE_CHILD, (uint32_t)(uintptr_t)node, node->owner, node->kind,
              node->variant - part_of(node) + part, place, 0, node->yaw & 0xFFFF);
}

static void splashes(node_t *node, const own_t *own, uint32_t place)
{
    for (uint32_t index = 0; index < SPLASHES && own->splashes[index].tint_frames >> 24; index++) child(node, index + 1, place);
}

/* what the game took from the kind's row, which holds nothing of ours: a speed of 1 */
static void start(node_t *node, const own_t *own)
{
    mhfu_vec3_t *place = &node->position;
    for (uint32_t word = 0; word < sizeof(node->record) / 4; word++) node->record[word] = own->record[word];
    node->volumes = (uint32_t)(uintptr_t)own->volumes;
    node->velocity.x *= own->speed;
    node->velocity.y *= own->speed;
    node->velocity.z *= own->speed;
    node->gravity = own->gravity;
    if (own->fuse) {
        place->y = floor_under(node);
    } else if (own->height != 0) {
        *place = *(const mhfu_vec3_t *)MEMORY(node->owner + MHFU_ENTITY_POSITION);
        place->y += own->height * *(const float *)MEMORY(node->owner + MHFU_ENTITY_RENDER_SCALE);
    } else {
        const float *pose = (const float *)MEMORY(mhfu_call(MHFU_BONE_POSE, node->owner, (uint32_t)node->bone));
        const mhfu_vec3_t *off = &own->offset;
        for (int axis = 0; axis < 3; axis++)
            (&place->x)[axis] += pose[axis] * off->x + pose[4 + axis] * off->y + pose[8 + axis] * off->z;
    }
    node->before = *place;
}

/* starts the strikes the owner's clip has reached; a clip that ends or is cut short ends it */
static uint32_t pattern(node_t *node, const own_t *own, uint32_t index)
{
    const uint32_t block = node->owner + MHFU_ENTITY_CLIP_BLOCKS;
    const uint32_t clip = mhfu_mem_read_u32(block + MHFU_CLIP_BLOCK_NODE);
    if (node->clock <= 1) {
        node->pattern.clip = clip;
        node->pattern.next = 0;
    }
    node->alive = 0;
    const mhfu_projectile_strike_t *strike =
        (const mhfu_projectile_strike_t *)((const uint8_t *)own + own->patterns[index]) + node->pattern.next;
    if (clip != node->pattern.clip || strike->frame == 0xFFFF) return gone(node);
    const float cursor = mhfu_mem_read_f32(block + MHFU_CLIP_BLOCK_PHASE);
    for (; (float)strike->frame <= cursor; strike++, node->pattern.next++) {
        float sine, cosine;
        node->position = *(const mhfu_vec3_t *)MEMORY(node->owner + MHFU_ENTITY_POSITION);
        mhfu_steer_sincos((uint16_t)(strike->angle + (own->turns ? node->yaw : 0)), &sine, &cosine);
        node->position.x += sine * (float)strike->distance;
        node->position.z += cosine * (float)strike->distance;
        child(node, 0, (uint32_t)(uintptr_t)&node->position);
    }
    return MHFU_PROJECTILE_MOTION_END;
}

/* the clock at which number `index` of the trail is left, one that is out before the node fades */
static int left_at(const own_t *own, int index)
{
    const int clock = 1 + index * own->trail.every;
    return own->life && clock + own->trail.life > own->life ? 0 : clock;
}

static void leave_trail(node_t *node, const own_t *own)
{
    if (!own->trail.life || own->trail.rides) return;
    const int index = (node->clock - 1) / own->trail.every;
    if (left_at(own, index) == node->clock) node->trail[index % TRAIL] = node->position;
}

/* 1: what is drawn next hides nothing behind it, 0: it does again */
static void see_through(uint32_t masked)
{
    uint32_t *next = (uint32_t *)MEMORY(MHFU_GE_LIST_PTR);
    *(uint32_t *)MEMORY(*next) = GE_DEPTH_MASK | masked;
    *next += 4;
}

static void trail(const node_t *node, const own_t *own, const mhfu_vec3_t *here, uint32_t model, uint32_t textures)
{
    const trail_t *trail = &own->trail;
    float sine, cosine;
    mhfu_steer_sincos((uint16_t)node->yaw, &sine, &cosine);
    const float ahead[] = {cosine, 0, -sine, 0, 0, 1, 0, 0, sine, 0, cosine, 0};
    const float *axes = trail->faces ? (const float *)MEMORY(mhfu_mem_read_u32(MHFU_CAM_FACING_PTR) + FACING) : ahead;
    float room[16 + 3];
    float *place = (float *)(((uintptr_t)room + 15) & ~(uintptr_t)15);
    int index = (node->clock - 1) / trail->every;
    for (int count = 0; count < TRAIL && index >= 0; count++, index--) {
        const int born = left_at(own, index), age = node->clock - born;
        if (!born) continue;
        if (age >= trail->life) break;
        mhfu_steer_sincos((uint16_t)((uint32_t)index * ROLL), &sine, &cosine);
        const float size = ((float)trail->start + (float)((trail->end - trail->start) * age) / (float)trail->life) * (1.0f / 0x100);
        const mhfu_vec3_t *at = trail->rides ? here : &node->trail[index % TRAIL];
        for (int axis = 0; axis < 4; axis++) {
            place[axis] = size * (cosine * axes[axis] + sine * axes[4 + axis]);
            place[4 + axis] = size * (cosine * axes[4 + axis] - sine * axes[axis]);
            place[8 + axis] = size * axes[8 + axis];
            place[12 + axis] = axis < 3 ? (&at->x)[axis] : 1.0f;
        }
        const int left = 2 * (trail->life - age);
        const uint32_t alpha = (trail->tint_alpha >> 24) * (uint32_t)(left < trail->life ? left : trail->life) / trail->life;
        mhfu_call(MHFU_PROJECTILE_DRAW_MESH, (uint32_t)(uintptr_t)node, model, textures, (uint32_t)(uintptr_t)place,
                  alpha << 24 | (trail->tint_alpha & 0xFFFFFF), trail->blend, trail->mesh);
    }
}

uint32_t mhfu_projectile_motion(node_t *node)
{
    const own_t *own = own_of(node);
    const int clock = node->clock;
    const uint32_t part = part_of(node);
    if (part - 1 < SPLASHES) { /* it grows, hits nobody and goes nowhere */
        const splash_t *splash = &own->splashes[part - 1];
        const int frames = (int)(splash->tint_frames >> 24);
        if (clock >= frames) return gone(node);
        const float size = (float)splash->start + (float)((splash->end - splash->start) * clock) / (float)frames;
        node->scale.x = node->scale.y = node->scale.z = size * (1.0f / 0x100);
        node->alive = 0;
        return MHFU_PROJECTILE_MOTION_END;
    }
    if (part && own->fuse) return pattern(node, own, part - SPLASHES - 1);
    if (own->life && clock > own->life) return gone(node);
    if (clock <= 1) start(node, own);
    if (own->fuse) {
        node->alive = clock < own->hits ? 0 : ACTIVE;
        if (clock == own->fuse) splashes(node, own, (uint32_t)(uintptr_t)&node->position);
        return MHFU_PROJECTILE_MOTION_END;
    }
    if (part && clock > 1) {
        /* a half wave from its second frame on, whose last step it keeps, as MHP3rd's orbs go */
        const int frames = own->swing_frames, at = clock > frames ? frames + 1 : clock;
        float sine, cosine;
        mhfu_steer_sincos((uint16_t)((2 * at - 3) * (MHFU_STEER_TURN / 4) / frames), &sine, &cosine);
        const float left = cosine * own->swings[part - SPLASHES - 1];
        mhfu_steer_sincos((uint16_t)node->yaw, &sine, &cosine);
        node->position.x += left * cosine;
        node->position.z -= left * sine;
    }
    leave_trail(node, own);
    return case_of(MHFU_PROJECTILE_MOTION_CASES, PLAIN);
}

uint32_t mhfu_projectile_land(node_t *node)
{
    const own_t *own = own_of(node);
    if (part_of(node) - 1 >= SPLASHES && !own->fuse) {
        const float hover = own->hover;
        if (hover == 0) return case_of(MHFU_PROJECTILE_LAND_CASES, PLAIN);
        const float floor = floor_under(node);
        if (node->before.y <= floor) return case_of(MHFU_PROJECTILE_LAND_CASES, PLAIN); /* a rise */
        if (node->position.y < floor + hover) node->position.y = floor + hover;
    }
    return MHFU_PROJECTILE_LAND_END;
}

uint32_t mhfu_projectile_init(const node_t *node) { return case_of(MHFU_PROJECTILE_INIT_CASES, own_of(node)->look); }
uint32_t mhfu_projectile_spin(const node_t *node) { return case_of(MHFU_PROJECTILE_SPIN_CASES, own_of(node)->look); }

uint64_t mhfu_projectile_draw(const node_t *node, uint32_t *step, uint32_t *color, uint32_t model,
                              uint32_t textures, uint32_t shared_model, uint32_t shared_textures)
{
    const own_t *own = own_of(node);
    const uint32_t part = part_of(node);
    if (*step == STEP_THING && own->trail.life && node->clock > 0 && !own->fuse && part - 1 >= SPLASHES) {
        const bool shared = own->trail.shared;
        see_through(1);
        trail(node, own, (const mhfu_vec3_t *)(step + 4), shared ? shared_model : model, shared ? shared_textures : textures);
        see_through(0);
    }
    if (*step == STEP_SHADOW) *step = STEP_NOTHING; /* it would stay on the ground */
    uint32_t mesh = own->mesh, frames = own->life, tint = own->tint;
    if (part - 1 < SPLASHES) {
        mesh = own->splashes[part - 1].mesh;
        tint = own->splashes[part - 1].tint_frames;
        frames = node->clock ? tint >> 24 : 0; /* no size yet */
    } else if (own->fuse) {
        frames = part ? 0 : own->swing_frames;
    } else if (!frames || node->clock < (int)frames - FADES) {
        return (uint64_t)mesh << 32 | case_of(MHFU_PROJECTILE_DRAW_CASES, own->look);
    }
    const int fades = (int)frames < FADES ? (int)frames : FADES;
    int left = (int)frames - node->clock;
    if (left < 0) left = 0;
    if (left > fades) left = fades;
    *color = (fades ? (uint32_t)left * 0xFF / (uint32_t)fades : 0) << 24 | (tint & 0xFFFFFF);
    return (uint64_t)mesh << 32 | MHFU_PROJECTILE_DRAW_COLORED;
}

uint32_t mhfu_projectile_impact(node_t *node, uint32_t place)
{
    const own_t *own = own_of(node);
    if (!own->fuse) splashes(node, own, place);
    node->kind = own->impact; /* the game's case asks for the number again */
    return case_of(MHFU_PROJECTILE_IMPACT_CASES, own->impact);
}

extern "C" const char mhfu_projectile_init_case[], mhfu_projectile_spin_case[], mhfu_projectile_motion_case[],
    mhfu_projectile_land_case[], mhfu_projectile_draw_case[], mhfu_projectile_impact_case[];

void mhfu_projectile_own(const own_t *own, uint32_t kind)
{
    static const struct { uint32_t cases; const char *lead; } LEADS[] = {
        {MHFU_PROJECTILE_INIT_CASES, mhfu_projectile_init_case},
        {MHFU_PROJECTILE_SPIN_CASES, mhfu_projectile_spin_case},
        {MHFU_PROJECTILE_MOTION_CASES, mhfu_projectile_motion_case},
        {MHFU_PROJECTILE_LAND_CASES, mhfu_projectile_land_case},
        {MHFU_PROJECTILE_DRAW_CASES, mhfu_projectile_draw_case},
        {MHFU_PROJECTILE_IMPACT_CASES, mhfu_projectile_impact_case},
    };
    g_own = own;
    for (const auto &one : LEADS) mhfu_mem_write_u32(one.cases + 4 * kind, (uint32_t)(uintptr_t)one.lead);
}
