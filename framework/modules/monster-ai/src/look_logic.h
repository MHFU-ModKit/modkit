/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The look's arithmetic (mhfu_em_look), as MHP3rd's engine has it; em_vhook.cpp's look() reads the
 * monster and calls it. */
#ifndef MHFU_CORE_LOOK_LOGIC_H
#define MHFU_CORE_LOOK_LOGIC_H

#include <stdint.h>

#include "mhfu/em_vhook.h"

#define LOOK_BACK 0.03f   /* the share of its reach a joint turns back by a frame */

/* Why a look cannot run, or NULL. */
static inline const char *look_check(const mhfu_em_look_t *look)
{
    if (look->joint_count < 1 || look->joint_count > MHFU_EM_LOOK_JOINTS) return "1..6 joints";
    if (look->clip_count > MHFU_EM_LOOK_CLIPS) return "too many clips";
    for (uint32_t index = 0; index < look->joint_count; index++) {
        const mhfu_em_neck_t *neck = &look->joints[index];
        if (neck->end <= neck->joint) return "a joint past the end of its own";
        if (neck->reach < 1 || neck->reach >= 0x4000) return "a reach outside a quarter turn";
    }
    for (uint32_t index = 0; index < look->clip_count; index++)
        if (!(look->clips[index].rate > 0 && look->clips[index].rate <= 1)) return "a rate outside 0..1";
    return 0;
}

/* The rate of the clip ENTITY.ANIM_INPUT[0] names, 0 for one the monster does not look in. */
static inline float look_rate(const mhfu_em_look_t *look, uint32_t input)
{
    for (uint32_t index = 0; index < look->clip_count; index++)
        if (look->clips[index].input == input) return look->clips[index].rate;
    return 0;
}

static inline int32_t look_sum(const mhfu_em_look_t *look)
{
    int32_t sum = 0;
    for (uint32_t index = 0; index < look->joint_count; index++) sum += look->joints[index].reach;
    return sum;
}

/* The angle of a joint a frame later: its share of `wanted`, which is held to `sum`, all joints'
 * reach, taken up by at most `rate` of its own. */
static inline int16_t look_step(int16_t angle, int32_t wanted, int32_t reach, int32_t sum, float rate)
{
    if (wanted > sum) wanted = sum;
    if (wanted < -sum) wanted = -sum;
    const int32_t want = (int32_t)((float)wanted * ((float)reach / (float)sum));
    const int32_t most = (int32_t)((float)reach * rate);
    const int32_t left = want - angle;
    return (int16_t)(left > most ? angle + most : left < -most ? angle - most : want);
}

/* A 4x4 of rows (three axes, then the place) turned about the vertical through (x, z), + the way
 * YAW grows. */
static inline void look_turn(volatile float *matrix, float x, float z, float sine, float cosine)
{
    for (int row = 0; row < 4; row++) {
        volatile float *line = matrix + 4 * row;
        const float from_x = row == 3 ? x : 0, from_z = row == 3 ? z : 0;
        const float side = line[0] - from_x, ahead = line[2] - from_z;
        line[0] = from_x + side * cosine + ahead * sine;
        line[2] = from_z + ahead * cosine - side * sine;
    }
}

#endif /* MHFU_CORE_LOOK_LOGIC_H */
