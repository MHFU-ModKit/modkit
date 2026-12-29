/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* A move's per-frame steering (mhfu/steer.h). */
#include "mhfu/steer.h"
#include "addresses.gen.h"

/* EM75_COLLIDED's mask: sectors 30, 31, 0 and 1, 22.5 degrees either side of straight ahead. */
static const uint32_t AHEAD = 0xC0000003u;
static const int SECTOR_SHIFT = 11; /* 32 sectors of 0x800 YAW units */

#define INLINE static inline __attribute__((always_inline))

/* atan(a) for a in [0, 1], within 1e-5 rad (Abramowitz and Stegun 4.4.49). */
INLINE float atan01(float ratio)
{
    float squared = ratio * ratio;
    return ratio * (0.9998660f +
                squared * (-0.3302995f + squared * (0.1801410f + squared * (-0.0851330f + squared * 0.0208351f))));
}

/* The public functions below, inlined so a step runs with no call and no stack frame. */
INLINE uint16_t bearing(float delta_x, float delta_z)
{
    const float PI_RADIANS = 3.14159265f;
    float abs_x = __builtin_fabsf(delta_x), abs_z = __builtin_fabsf(delta_z);
    if (abs_x == 0 && abs_z == 0) return 0;
    float radians = abs_x < abs_z ? atan01(abs_x / abs_z) : PI_RADIANS / 2 - atan01(abs_z / abs_x);
    if (delta_z < 0) radians = PI_RADIANS - radians;
    if (delta_x < 0) radians = -radians;
    float units = radians * (MHFU_STEER_TURN / (2 * PI_RADIANS));
    return (uint16_t)(int32_t)(units < 0 ? units - 0.5f : units + 0.5f);
}

INLINE uint16_t toward(uint16_t yaw, uint16_t want, uint16_t rate)
{
    int32_t turn = (uint16_t)(want - yaw); /* TURN_TOWARD turns a half turn the positive way */
    if (turn > 0x8000) turn -= MHFU_STEER_TURN;
    if (turn > rate) return (uint16_t)(yaw + rate);
    if (turn < -(int32_t)rate) return (uint16_t)(yaw - rate);
    return want;
}

INLINE int32_t share(int32_t total, uint16_t frames, uint16_t frame)
{
    if (frames == 0 || frames > 0x7FFF || frame >= frames) return 0;
    if (total >= MHFU_STEER_TURN || total <= -MHFU_STEER_TURN) return 0;
    return total * (frame + 1) / frames - total * frame / frames;
}

/* clip frame `frame` is in the window [from, to); both 0 is the whole move */
INLINE int in_window(uint16_t from, uint16_t until, float frame)
{
    return (!from && !until) || (frame >= (float)from && frame < (float)until);
}

INLINE uint32_t ahead(uint16_t dir)
{
    uint32_t sector = dir >> SECTOR_SHIFT;
    return (AHEAD << sector) | (AHEAD >> ((32 - sector) & 31));
}

INLINE int wall(uint32_t sectors, uint8_t stuck, uint16_t dir)
{
    if (!(sectors & ahead(dir))) return MHFU_STEER_GO;
    return stuck ? MHFU_STEER_STUCK : MHFU_STEER_WALL;
}

/* YAW at clip frame `cursor`: keys every KEY_STEP frames, the last at `end` when that is
 * nearer, joined by straight lines the short way; held outside them. */
INLINE uint16_t curve(const volatile mhfu_steer_spec_t *spec, float cursor, float end)
{
    uint32_t count = spec->key_count < MHFU_STEER_KEYS ? spec->key_count : MHFU_STEER_KEYS;
    if (!count) return 0;
    if (cursor <= 0) return spec->keys[0];
    uint32_t index = (uint32_t)(cursor / MHFU_STEER_KEY_STEP);
    if (index >= count - 1) return spec->keys[count - 1];
    float frame_start = (float)(index * MHFU_STEER_KEY_STEP), frame_end = (float)((index + 1) * MHFU_STEER_KEY_STEP);
    if (index + 1 == count - 1 && end > frame_start && end < frame_end) frame_end = end;
    float fraction = (cursor - frame_start) / (frame_end - frame_start);
    if (fraction > 1) fraction = 1;
    float delta = (float)(int16_t)(uint16_t)(spec->keys[index + 1] - spec->keys[index]) * fraction;
    return (uint16_t)(spec->keys[index] + (int32_t)(delta < 0 ? delta - 0.5f : delta + 0.5f));
}

/* sin and cos of YAW `yaw`: the quadrant by integer steps, the rest by series on [-pi/4, pi/4) */
INLINE void yaw_sincos(uint16_t yaw, float *sin_out, float *cos_out)
{
    const float RAD = 6.28318531f / MHFU_STEER_TURN;
    uint32_t quadrant = (((uint32_t)yaw + 0x2000u) >> 14) & 3u;
    float angle = (float)(int16_t)(uint16_t)(yaw - (quadrant << 14)) * RAD, angle_squared = angle * angle;
    float sine = angle * (1 + angle_squared * (-1.0f / 6 + angle_squared * (1.0f / 120 + angle_squared * (-1.0f / 5040 + angle_squared / 362880))));
    float cosine = 1 + angle_squared * (-0.5f + angle_squared * (1.0f / 24 + angle_squared * (-1.0f / 720 + angle_squared / 40320)));
    *sin_out = quadrant == 0 ? sine : quadrant == 1 ? cosine : quadrant == 2 ? -sine : -cosine;
    *cos_out = quadrant == 0 ? cosine : quadrant == 1 ? -sine : quadrant == 2 ? -cosine : sine;
}

/* the travel curve at `clock`: the samples joined by straight lines, held outside them; (0, 0)
 * without any */
INLINE void path(const volatile mhfu_steer_spec_t *spec, float clock, float *x, float *z)
{
    const float UNIT = 1.0f / MHFU_STEER_TRAVEL_SCALE;
    uint32_t count = spec->sample_count < MHFU_STEER_SAMPLES ? spec->sample_count : MHFU_STEER_SAMPLES;
    *x = *z = 0;
    if (!count) return;
    float position = clock / MHFU_STEER_KEY_STEP;
    uint32_t index = 0;
    float fraction = 0;
    if (position >= (float)(count - 1)) {
        index = count - 1;
    } else if (position > 0) {
        index = (uint32_t)position;
        fraction = position - (float)index;
    }
    float sample_x = spec->samples[index].x, sample_z = spec->samples[index].z;
    if (fraction > 0) {
        sample_x += ((float)spec->samples[index + 1].x - sample_x) * fraction;
        sample_z += ((float)spec->samples[index + 1].z - sample_z) * fraction;
    }
    *x = sample_x * UNIT;
    *z = sample_z * UNIT;
}

/* how much of a spread across the clip frames (low, high] the cursor has covered at `frame`: 0 to 1 */
INLINE float ramp(uint16_t low, uint16_t high, float frame)
{
    if (high <= low || frame >= (float)high) return 1;
    return frame <= (float)low ? 0 : (frame - (float)low) / (float)(high - low);
}

INLINE int32_t round_to(float value) { return (int32_t)(value < 0 ? value - 0.5f : value + 0.5f); }

/* the code turn at `clock`: the values joined by straight lines the short way, held outside them; 0
 * without any */
INLINE float code_turn(const volatile mhfu_steer_spec_t *spec, float clock)
{
    uint32_t count = spec->turn_count < MHFU_STEER_TURNS ? spec->turn_count : MHFU_STEER_TURNS;
    if (!count) return 0;
    float position = clock / MHFU_STEER_KEY_STEP;
    uint32_t index = 0;
    float fraction = 0;
    if (position >= (float)(count - 1)) {
        index = count - 1;
    } else if (position > 0) {
        index = (uint32_t)position;
        fraction = position - (float)index;
    }
    float value = spec->turns[index];
    if (fraction > 0) value += (float)(int16_t)(spec->turns[index + 1] - spec->turns[index]) * fraction;
    return value;
}

/* what the code turn turns in all */
INLINE float code_turn_total(const volatile mhfu_steer_spec_t *spec)
{
    uint32_t count = spec->turn_count < MHFU_STEER_TURNS ? spec->turn_count : MHFU_STEER_TURNS;
    return count ? (float)spec->turns[count - 1] : 0.0f;
}

/* mhfu_steer_angle, inlined */
INLINE int16_t aim_of(const volatile float *pos, const mhfu_vec3_t *target, uint16_t base)
{
    if (!target) return 0;
    float delta_x = target->x - pos[0], delta_z = target->z - pos[2];
    if (delta_x == 0 && delta_z == 0) return 0;
    return (int16_t)(uint16_t)(bearing(delta_x, delta_z) - base);
}

/* What a windowed aim turns `angle` away from the target: the short way and at most `most`, or,
 * past half a turn, always to the side of `most`'s sign. */
INLINE int32_t aim_total(int32_t angle, int32_t most)
{
    const int32_t half = MHFU_STEER_TURN / 2;
    if (most > half && angle < 0) angle += MHFU_STEER_TURN;
    if (most < -half && angle > 0) angle -= MHFU_STEER_TURN;
    const int32_t size = most < 0 ? -most : most;
    return angle > size ? size : angle < -size ? -size : angle;
}

/* A turn rate at clip speed 1 as it is at `speed` (the donor's ent[0xAC4]): CLIP_BLOCK.SPEED is 2
 * a frame calm, so the rate is times speed / 2. */
INLINE uint16_t paced(uint16_t rate, float speed)
{
    if (!(speed > 0)) return 0;
    float scaled = (float)rate * speed * 0.5f + 0.5f;
    return scaled >= 65535.0f ? 0xFFFF : (uint16_t)scaled;
}

/* How a move's clip goes on in one AI frame. */
typedef struct {
    float before, cursor;
    float loop_start, end;
    float speed;
    bool  loop;  /* it went back */
    bool  first; /* the AI frame that started the clip */
    bool  stood; /* still on the frame it started at, blending in */
} advance_t;

INLINE bool turns_now(const volatile mhfu_steer_t *steer, const advance_t *advance)
{
    if (steer->hold == MHFU_STEER_HOLD_ONLY) return advance->stood;
    if (advance->stood && steer->hold == MHFU_STEER_HOLD_STANDS) return false;
    return in_window(steer->win_from, steer->win_to, advance->before);
}

/* the YAW units one of a move's modes turns `base` by in this AI frame */
INLINE int32_t turn_of(volatile mhfu_steer_t *steer, const volatile float *pos,
                       const mhfu_vec3_t *target, uint16_t base, uint32_t frame, const advance_t *advance)
{
    const uint8_t mode = steer->turn;
    if (mode == MHFU_STEER_AIM && steer->win_to && advance->first)
        steer->total = aim_total(aim_of(pos, target, base), steer->total);
    if (advance->first) return 0;
    if (mode == MHFU_STEER_HUNTER || mode == MHFU_STEER_AWAY) {
        if (!target || !turns_now(steer, advance)) return 0;
        uint16_t want = bearing(target->x - pos[0], target->z - pos[2]);
        if (mode == MHFU_STEER_AWAY) want = (uint16_t)(want + MHFU_STEER_TURN / 2);
        return (int16_t)(uint16_t)(toward(base, want, paced(steer->rate, advance->speed)) - base);
    }
    if ((mode == MHFU_STEER_FIXED || mode == MHFU_STEER_AIM) && steer->win_to) {
        const uint16_t low = steer->win_from, high = steer->win_to;
        const int32_t units = steer->total;
        if (high <= low || units >= MHFU_STEER_TURN || units <= -MHFU_STEER_TURN) return 0;
        const float total = (float)units;
        int32_t turned = round_to(total * ramp(low, high, advance->cursor))
                       - round_to(total * ramp(low, high, advance->before));
        if (advance->loop)
            turned += round_to(total * ramp(low, high, advance->end))
                    - round_to(total * ramp(low, high, advance->loop_start));
        return turned;
    }
    if (mode == MHFU_STEER_FIXED)
        return share(steer->total, steer->frames, (uint16_t)(frame - 1));
    return 0;
}

extern "C" {

uint16_t mhfu_steer_bearing(float delta_x, float delta_z) { return bearing(delta_x, delta_z); }

uint16_t mhfu_steer_toward(uint16_t yaw, uint16_t want, uint16_t rate)
{
    return toward(yaw, want, rate);
}

int16_t mhfu_steer_angle(const float *position, const mhfu_vec3_t *target, uint16_t yaw)
{
    return aim_of(position, target, yaw);
}

int32_t mhfu_steer_share(int32_t total, uint16_t frames, uint16_t frame)
{
    return share(total, frames, frame);
}

uint32_t mhfu_steer_ahead(uint16_t dir) { return ahead(dir); }

void mhfu_steer_sincos(uint16_t yaw, float *sine, float *cosine) { yaw_sincos(yaw, sine, cosine); }

int mhfu_steer_wall(uint32_t sectors, uint8_t stuck, uint16_t dir)
{
    return wall(sectors, stuck, dir);
}

int mhfu_steer_step(void *entity, const mhfu_vec3_t *hunter, const mhfu_steer_t *steer,
                    uint16_t frame)
{
    volatile uint8_t *entity_bytes = (volatile uint8_t *)entity;
    if (steer->walls) {
        uint32_t sectors = *(volatile uint32_t *)(entity_bytes + MHFU_ENTITY_WALL_SECTORS);
        int wall_state = wall(sectors, entity_bytes[MHFU_ENTITY_STUCK_WALL], steer->dir);
        if (wall_state != MHFU_STEER_GO) return wall_state;
    }
    volatile uint16_t *yaw = (volatile uint16_t *)(entity_bytes + MHFU_ENTITY_YAW);
    if (steer->turn == MHFU_STEER_HUNTER || steer->turn == MHFU_STEER_AWAY) {
        if (in_window(steer->win_from, steer->win_to, (float)frame)) {
            volatile float *pos = (volatile float *)(entity_bytes + MHFU_ENTITY_POSITION);
            uint16_t want = bearing(hunter->x - pos[0], hunter->z - pos[2]);
            if (steer->turn == MHFU_STEER_AWAY) want = (uint16_t)(want + MHFU_STEER_TURN / 2);
            *yaw = toward(*yaw, want, steer->rate);
        }
    } else if (steer->turn == MHFU_STEER_FIXED) {
        *yaw = (uint16_t)(*yaw + share(steer->total, steer->frames, frame));
    }
    return MHFU_STEER_GO;
}

void mhfu_steer_init_spec(mhfu_steer_spec_t *spec)
{
    uint8_t *bytes = (uint8_t *)spec;
    for (unsigned index = 0; index < sizeof(*spec); index++) bytes[index] = 0;
    spec->stuck_sub = 6;
    spec->stuck_mode = 1;
}

uint16_t mhfu_steer_curve(const volatile mhfu_steer_spec_t *spec, float cursor)
{
    return curve(spec, cursor, (float)(MHFU_STEER_KEYS * MHFU_STEER_KEY_STEP));
}

uint16_t mhfu_steer_speed(const volatile mhfu_steer_spec_t *spec, float cursor)
{
    uint16_t percent = 100;
    for (unsigned index = 0; index < spec->speed_count && index < MHFU_STEER_SPEEDS; index++)
        if (cursor >= (float)spec->speeds[index].frame) percent = spec->speeds[index].percent;
    return percent;
}

/* the weight the clip has in the pose of this AI frame while the engine blends it in: `left` of
 * `blend` still to count down */
static float weight(int32_t left, uint16_t blend)
{
    if (!blend || left <= 0) return 1;
    const float rest = (float)((left < blend ? left : blend) - 1) / (float)blend;
    return 1 - rest * rest * (3 - 2 * rest);
}

/* the monster's own x, z along `heading`, into world x and z */
static void turned(uint16_t heading, float *x, float *z)
{
    float sin_yaw, cos_yaw;
    mhfu_steer_sincos(heading, &sin_yaw, &cos_yaw);
    const float world_x = *x * cos_yaw + *z * sin_yaw;
    *z = *z * cos_yaw - *x * sin_yaw;
    *x = world_x;
}

/* where the target stands now: the bearing the lunge goes along unless it keeps an older one or
 * goes ahead, and its length, the one it has if `turns` */
static void sight(volatile mhfu_steer_state_t *state, const volatile float *pos,
                  const mhfu_vec3_t *target, float size, bool turns)
{
    const volatile mhfu_steer_lunge_t *lunge = &state->now.lunge;
    const float delta_x = target->x - pos[0], delta_z = target->z - pos[2];
    const float distance = __builtin_sqrtf(delta_x * delta_x + delta_z * delta_z);
    if (!(distance > 0)) return;
    float length = state->lunge_x * state->sight_x + state->lunge_z * state->sight_z;
    float way_x = delta_x / distance, way_z = delta_z / distance;
    if (lunge->sight == MHFU_LUNGE_AHEAD) mhfu_steer_sincos(state->base, &way_x, &way_z);
    if (!(lunge->hi && lunge->sight == MHFU_LUNGE_KEPT)) {
        state->sight_x = way_x;
        state->sight_z = way_z;
    }
    const float near = lunge->near * size, span = lunge->span * size;
    if (!turns) length = 0;
    if (!turns && lunge->hi && distance >= near) {
        float fraction = span > 0 ? (distance - near) / span : 1;
        length = (lunge->base + lunge->range * (fraction < 1 ? fraction : 1)) * size;
    }
    state->lunge_x = length * state->sight_x;
    state->lunge_z = length * state->sight_z;
}

int mhfu_steer_move(void *entity, const mhfu_vec3_t *target, volatile mhfu_steer_state_t *state,
                    uint32_t frame, const mhfu_steer_clip_t *clip)
{
    volatile uint8_t *entity_bytes = (volatile uint8_t *)entity;
    volatile uint16_t *yaw = (volatile uint16_t *)(entity_bytes + MHFU_ENTITY_YAW);
    volatile float *pos = (volatile float *)(entity_bytes + MHFU_ENTITY_POSITION);
    volatile mhfu_steer_spec_t *spec = &state->now;
    const bool first = frame == 0;
    const float start = clip->start, cursor = first ? start : clip->cursor;
    const float loop_start = clip->loop_start, end = clip->end;
    const float size = *(volatile float *)(entity_bytes + MHFU_ENTITY_SIZE_SCALE);
    float before = state->cursor;
    float stood = state->stood;
    bool loop = false;
    if (first) {
        volatile uint32_t *dest_words = (volatile uint32_t *)&state->now;
        volatile uint32_t *from = (volatile uint32_t *)&state->next;
        for (unsigned word = 0; word < sizeof(mhfu_steer_spec_t) / 4; word++) dest_words[word] = from[word];
        if (!state->keep) state->base = *yaw;
        state->yaw0 = state->base;   /* travel is in the entity's own frame, not the drawn one */
        state->way = spec->along < MHFU_STEER_ALONG_TARGET ? state->base
                   : (uint16_t)(state->base + aim_of(pos, target, state->base));
        state->keep = 0;
        state->ramp = (int16_t)(uint16_t)(*yaw - state->base - curve(spec, start, end));
        state->wall = MHFU_STEER_GO;
        before = start;
        state->stood = stood = 0;
        state->turn_scale = 1;
        if (spec->steer.turn == MHFU_STEER_AIM && !spec->steer.win_to) {
            float total = code_turn_total(spec);
            state->turn_scale = total != 0 ? (float)aim_of(pos, target, state->base) / total : 0.0f;
        }
        state->lunge_x = state->lunge_z = 0;
        if (target) sight(state, pos, target, size, false);
    } else {
        if (spec->steer.walls && frame > 1) {
            int wall_state = wall(*(volatile uint32_t *)(entity_bytes + MHFU_ENTITY_WALL_SECTORS),
                         entity_bytes[MHFU_ENTITY_STUCK_WALL], spec->steer.dir);
            if (wall_state != MHFU_STEER_GO) {
                state->wall = (uint8_t)wall_state;
                return wall_state;
            }
        }
        loop = cursor < before;
        if (loop) /* the turn of the frames it skipped back over stays */
            state->base = (uint16_t)(state->base + curve(spec, end, end) - curve(spec, loop_start, end));
    }
    const advance_t advance = {before, cursor, loop_start, end, clip->speed, loop, first,
                               !first && before == start && cursor == start};
    state->cursor = cursor;
    /* what a cursor is on the clock, before this AI frame and from it on */
    const float clock_before = before - start + stood;
    if (advance.stood && !spec->settles) state->stood = stood += MHFU_STEER_KEY_STEP;
    const float offset = stood - start;
    const auto travel = [&](uint16_t heading) __attribute__((noinline)) {
        float start_x = 0, start_z = 0, end_x, end_z;
        if (!advance.first) path(spec, clock_before, &start_x, &start_z);
        path(spec, cursor + offset, &end_x, &end_z);
        float local_x = end_x - start_x, local_z = end_z - start_z;
        if (loop) {
            path(spec, loop_start + offset, &start_x, &start_z);
            path(spec, end + offset, &end_x, &end_z);
            local_x += end_x - start_x;
            local_z += end_z - start_z;
        }
        turned(heading, &local_x, &local_z);
        if (spec->along != MHFU_STEER_ALONG_TARGET_Z) pos[0] += local_x * size;
        pos[2] += local_z * size;
    };
    const bool leads = spec->along == MHFU_STEER_ALONG_FACED;
    if (spec->sample_count && leads) travel(state->base);
    if (advance.stood && spec->settles) {
        const float reach = size * clip->speed / (MHFU_STEER_KEY_STEP * MHFU_STEER_TRAVEL_SCALE);
        state->base = (uint16_t)(state->base + state->settle.turn);
        pos[0] += (float)state->settle.slide.x * reach;
        pos[2] += (float)state->settle.slide.z * reach;
    }
    for (unsigned index = 0; index <= spec->extra_count && index <= MHFU_STEER_EXTRAS; index++) {
        volatile mhfu_steer_t *steer = index ? &spec->extras[index - 1] : &spec->steer;
        state->base = (uint16_t)(state->base + turn_of(steer, pos, target, state->base, frame, &advance));
    }
    if (spec->turn_count) {
        const float scale = state->turn_scale;
        int32_t turned = round_to(scale * code_turn(spec, cursor + offset));
        if (!advance.first) turned -= round_to(scale * code_turn(spec, clock_before));
        if (loop)
            turned += round_to(scale * code_turn(spec, end + offset))
                    - round_to(scale * code_turn(spec, loop_start + offset));
        state->base = (uint16_t)(state->base + turned);
    }
    const float share = weight(clip->blend, state->blend);
    /* the engine draws the pose of the whole clip frame */
    const float drawn = (float)(int32_t)cursor;
    *yaw = (uint16_t)(state->base + curve(spec, drawn, end) + round_to((float)state->ramp * (1 - share)));
    state->yaw = *yaw;
    if (clip->leads && state->blend && clip->blend > 0 && !(clip->still && share < 1)) {
        const float reach = share * size * clip->speed / (MHFU_STEER_KEY_STEP * MHFU_STEER_TRAVEL_SCALE);
        float lead_x = (float)clip->lead.x * reach, lead_z = (float)clip->lead.z * reach;
        turned(state->base, &lead_x, &lead_z);
        pos[0] += lead_x;
        pos[2] += lead_z;
    }

    if (spec->sample_count && !leads)
        travel(spec->along == MHFU_STEER_ALONG_FACING ? state->base : state->way);
    if (spec->lunge.hi) {
        const float at = (float)spec->lunge.at;
        const bool looks = before < at && cursor >= at;
        if (target && (looks || spec->lunge.sight == MHFU_LUNGE_NOW))
            sight(state, pos, target, size, !looks);
        uint16_t low = spec->lunge.lo, high = spec->lunge.hi;
        float lunge_fraction = ramp(low, high, cursor) - ramp(low, high, before);
        if (loop) lunge_fraction += ramp(low, high, end) - ramp(low, high, loop_start);
        if (spec->along != MHFU_STEER_ALONG_TARGET_Z) pos[0] += state->lunge_x * lunge_fraction;
        pos[2] += state->lunge_z * lunge_fraction;
    }
    return MHFU_STEER_GO;
}

#ifndef MHFU_HOST
int mhfu_steer_frame(uint32_t entity, const mhfu_steer_t *steer, uint16_t frame)
{
    const mhfu_vec3_t *hunter =
        (const mhfu_vec3_t *)(MHFU_PLAYER_ENTITY + MHFU_ENTITY_POSITION);
    return mhfu_steer_step((void *)entity, hunter, steer, frame);
}
#endif

} /* extern "C" */
