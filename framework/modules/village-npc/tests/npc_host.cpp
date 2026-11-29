/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* npc.cpp's pure parts (src/npc_logic.h) for the host test, through ctypes. */
#include "../src/npc_logic.h"

extern "C" {
int npc_host_rows(uint8_t *out, const uint8_t *shipped, const uint8_t *chars, const float *sizes,
                  int count, uint32_t home)
{
    return npc_rows(out, shipped, chars, sizes, count, home);
}
void npc_host_home(uint8_t *out, uint32_t address) { npc_home(out, address); }
int npc_host_chunk(uint32_t buffer, uint32_t bytes, uint32_t rows, uint8_t count)
{
    return npc_chunk_patches(buffer, bytes, rows, count);
}
int npc_host_slot(uint32_t index, uint32_t count) { return npc_slot_of(index, count); }
void npc_host_point(float hunter_x, float hunter_z, uint16_t yaw, float right, float ahead, float *x, float *z)
{
    npc_hunter_point(hunter_x, hunter_z, yaw, right, ahead, x, z);
}
uint16_t npc_host_turn(uint16_t yaw, const npc_face_t *face, float npc_x, float npc_z, float hunter_x, float hunter_z,
                       uint16_t hunter_yaw)
{
    return npc_turn(yaw, face, npc_x, npc_z, hunter_x, hunter_z, hunter_yaw);
}
uint32_t npc_host_clip(const uint8_t *pack, uint32_t stream, uint32_t entry)
{
    return npc_clip(pack, stream, entry);
}
uint32_t npc_host_first_clip(const uint8_t *pack, uint32_t stream, uint32_t entry)
{
    return npc_first_clip(pack, stream, entry);
}
int npc_host_roots(const uint8_t *skel, uint32_t size, uint16_t *roots)
{
    return npc_part_roots(skel, size, roots);
}
uint32_t npc_host_sub(const uint8_t *pac, uint32_t size, uint32_t magic, uint32_t *sub_size)
{
    return npc_pac_sub(pac, size, magic, sub_size);
}
uint16_t npc_host_step(npc_anim_t *anim, const npc_play_t *req, int playing)
{
    return npc_anim_step(anim, req, playing);
}
uint16_t npc_host_spawn(npc_anim_t *anim, const npc_play_t *req) { return npc_anim_spawn(anim, req); }
void npc_host_take(npc_course_t *course, const npc_face_order_t *face_order, const npc_arrive_order_t *arrive_order)
{
    npc_course_take(course, face_order, arrive_order);
}
uint16_t npc_host_frame(npc_anim_t *anim, const npc_play_t *req, int playing, npc_course_t *course,
                        float npc_x, float npc_z, float hunter_x, float hunter_z, uint16_t hunter_yaw)
{
    return npc_frame_entry(anim, req, playing, course, npc_x, npc_z, hunter_x, hunter_z, hunter_yaw);
}
float npc_host_speed(float scale) { return npc_speed(scale); }
int npc_host_alive(uint32_t vtable, uint8_t kind, uint16_t index, int slot, uint32_t age_us,
                   uint32_t fresh_us)
{
    return npc_alive(vtable, kind, index, slot, age_us, fresh_us);
}
}
