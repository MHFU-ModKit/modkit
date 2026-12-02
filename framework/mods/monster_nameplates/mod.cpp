/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* monster_nameplates: name, registry slot and HP over every monster in view, toggled by a
 * double tap of SELECT. The example C mod: a post helper on the HUD master-draw call. */
#include "mhfu/mhfu.h"
#include "addresses.gen.h"
#include "hooks.gen.h"
#include <pspctrl.h>

#define MOD_ID "monster_nameplates"

#define SCREEN_CX   240.0f   /* half the 480x272 viewport */
#define SCREEN_CY   136.0f
#define DOUBLE_TAP  20       /* HUD frames between the two SELECT presses */
#define LABEL_LEN   48       /* UTF-16 units, terminator included */
#define MAX_LABELS  16

/* The engine's 12-byte text descriptor; unknown_4..advance copy its banner template. */
typedef struct {
    uint16_t x, y;
    uint8_t  unknown_4, unknown_5, unknown_6, advance;
    uint32_t text;   /* UTF-16LE, 0-terminated */
} text_desc_t;

static int g_enabled;
static int g_tap_age = DOUBLE_TAP;
static int g_prev_select;

/* The engine's view and projection matrices (column-major), read once per HUD frame. */
static float g_view[16], g_projection[16];

static void load_matrices(void)
{
    for (int index = 0; index < 16; index++) {
        g_view[index] = mhfu_mem_read_f32(MHFU_CAM_VIEW_MATRIX + index * 4);
        g_projection[index] = mhfu_mem_read_f32(MHFU_CAM_PROJ_MATRIX + index * 4);
    }
}

static void mat_vec(const float *matrix, const float *vector, float *out)
{
    for (int row = 0; row < 4; row++)
        out[row] = matrix[row] * vector[0] + matrix[4 + row] * vector[1] + matrix[8 + row] * vector[2] + matrix[12 + row] * vector[3];
}

/* World point to screen pixel; 0 when it is behind the camera. */
static int project(mhfu_vec3_t point, float *screen_x, float *screen_y)
{
    float world[4] = { point.x, point.y, point.z, 1.0f }, eye[4], clip[4];
    mat_vec(g_view, world, eye);
    mat_vec(g_projection, eye, clip);
    if (clip[3] < 1.0f) return 0;
    *screen_x = SCREEN_CX + clip[0] / clip[3] * SCREEN_CX;
    *screen_y = SCREEN_CY - clip[1] / clip[3] * SCREEN_CY;
    return 1;
}

/* Appends text to the label at length; returns the new length. */
static int put_str(uint16_t *label, int length, const char *text)
{
    while (*text && length < LABEL_LEN - 1) label[length++] = (uint8_t)*text++;
    label[length] = 0;
    return length;
}

static int put_uint(uint16_t *label, int length, unsigned value)
{
    char digits[12];
    int digit_count = 0;
    do { digits[digit_count++] = (char)('0' + value % 10); value /= 10; } while (value);
    while (digit_count && length < LABEL_LEN - 1) label[length++] = (uint8_t)digits[--digit_count];
    label[length] = 0;
    return length;
}

static uint16_t    g_labels[MAX_LABELS][LABEL_LEN];
static text_desc_t g_descriptor;

static void draw_label(uint32_t hud_ctx, int x, int y, const uint16_t *text)
{
    if (x < -48 || x > 528 || y < -16 || y > 288) return;
    g_descriptor.x = (uint16_t)x;
    g_descriptor.y = (uint16_t)y;
    g_descriptor.unknown_4 = 0x0E; g_descriptor.unknown_5 = 0x0E; g_descriptor.unknown_6 = 0x00; g_descriptor.advance = 0x0E;
    g_descriptor.text = (uint32_t)(uintptr_t)text;
    mhfu_call(MHFU_HUD_TEXT_DRAW, hud_ctx, (uint32_t)(uintptr_t)&g_descriptor);
}

static void poll_toggle(void)
{
    SceCtrlData pad;
    sceCtrlPeekBufferPositive(&pad, 1);
    int select = (pad.Buttons & PSP_CTRL_SELECT) != 0;
    if (g_tap_age < DOUBLE_TAP) g_tap_age++;
    if (select && !g_prev_select) {
        if (g_tap_age < DOUBLE_TAP) {
            g_enabled = !g_enabled;
            g_tap_age = DOUBLE_TAP;
            mhfu_log("[nameplates] %s", g_enabled ? "on" : "off");
        } else {
            g_tap_age = 0;
        }
    }
    g_prev_select = select;
}

/* After every HUD draw, with the GE's 2D list still open; a0 was the HUD context. */
static void hud_post(mhfu_regs_t *regs)
{
    poll_toggle();
    if (!g_enabled || mhfu_world_screen_state() != MHFU_WORLD_SCREEN_IN_AREA) return;
    load_matrices();
    int drawn = 0;
    for (int slot = 1; slot < MHFU_ENTITY_REGISTRY_COUNT && drawn < MAX_LABELS; slot++) {
        uint32_t entity = mhfu_entity_at(slot);
        uint8_t type = mhfu_entity_monster_type(entity);   /* 0 for an empty or bad slot */
        uint16_t health = mhfu_entity_hp(entity);
        if (type == 0 || type == 0xFF || health == 0 || health > 60000) continue;

        mhfu_vec3_t head = mhfu_entity_pos(entity);
        float size = mhfu_entity_size(entity);
        head.y += 150.0f + (size > 0.0f ? size : 1.0f) * 120.0f;
        float screen_x, screen_y;
        if (!project(head, &screen_x, &screen_y)) continue;

        /* "Tigrex #slot hp": the slot tells identical clones apart */
        uint16_t *label = g_labels[drawn++];
        const char *name = mhfu_monster_name(type);
        int length = put_str(label, 0, name ? name : "Monster");
        length = put_str(label, length, " #");
        length = put_uint(label, length, (unsigned)slot);
        length = put_str(label, length, " ");
        put_uint(label, length, health);
        draw_label(regs->a0, (int)screen_x - 20, (int)screen_y, label);
    }
}

static int nameplates_init(void)
{
    const mhfu_hook_target_t target = {.owner = MOD_ID, .post = hud_post};
    mhfu_hook_rc_t result = mhfu_hook_install(MHFU_HOOK_NAMEPLATES_HUD, &target);
    if (result != MHFU_HOOK_OK) {
        mhfu_log("[nameplates] install failed rc=%d", (int)result);
        return -1;
    }
    mhfu_log("[nameplates] installed; double-tap SELECT to toggle");
    return 0;
}

MHFU_MOD(.id = MOD_ID, .version = "0.2", .init = nameplates_init);
