/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Freecam: flies the camera by overriding the engine's orbit-camera inputs, so
 * the engine still builds eye, matrix and GE upload itself. Toggle: double-tap
 * SELECT. Not installed, and without Lua bindings until it is: that toggle collides
 * with monster_nameplates' (see freecam_install).
 *
 * The quest camera update (MHFU_CAM_ORBIT_UPDATE) builds eye = pivot +
 * R(euler angles) * offset:
 *   - injection 1, MHFU_CAM_ORBIT_INPUTS (quest only): after pivot and angles
 *     are set, before they are consumed; writes our pivot x/z and freezes the
 *     angle temps (radians);
 *   - injection 3, MHFU_CAM_EYE_Y_STORE: eye_y follows our height, so vertical
 *     flight moves the camera only;
 *   - injection 4, MHFU_CAM_VIEW_DIR, entry (quest and village): the toggle, the
 *     pad, the village eye and look-at = eye + aim.
 */
#include <pspctrl.h>
#include <math.h>

#include "mhfu/mhfu.h"
#include "internal.h"

/* displaced instructions the stubs replay */
#define ENC_SWC1_F1_S4_44  0xE6810044u
#define ENC_LWC1_F1_S4_58  0xC6810058u
#define ENC_SWC1_F0_SP_1C  0xE7A0001Cu
#define ENC_LWC1_F0_SP_1C  0xC7A0001Cu

static volatile int   g_fc_active   = 0;
static volatile int   g_fc_inited   = 0;
static volatile int   g_fc_ang_cap  = 0;   /* quest orbit-angle seed captured        */
static float    g_fc_pivot[3] = {0,0,0};   /* camera focus x/z (eye anchor)           */
static float    g_fc_height    = 0.0f;     /* camera focus Y (eye_y anchor)           */
static float    g_fc_ang_seed[3] = {0,0,0};/* frozen orbit angles (no eye-orbit)      */
static float    g_fc_yaw       = 0.0f;     /* AIM yaw   (free-look)                    */
static float    g_fc_pitch     = 0.0f;     /* AIM pitch (free-look)                    */
static float    g_fc_move_spd  = 25.0f;
static float    g_fc_rot_spd   = 0.035f;
static float    g_fc_look_dist = 300.0f;   /* look-at distance ahead of the eye      */
static int      g_fc_prev_sel  = 0;
static int      g_fc_tap_age   = 99999;
static uint32_t *g_orbit_stub = 0;
static uint32_t *g_eye_y_stub = 0;
static uint32_t *g_view_dir_stub = 0;

/* injection 4, quest and village: the toggle and the pad; flies the village eye
 * (nothing else writes it) and sets the look-at to eye + aim. */
static void mhfu_lua_cam_target_c(void)
{
    SceCtrlData pad; sceCtrlPeekBufferPositive(&pad, 1);
    unsigned buttons = pad.Buttons;
    int select_held = (buttons & PSP_CTRL_SELECT) ? 1 : 0;
    if (g_fc_tap_age < 1000000) g_fc_tap_age++;
    if (select_held && !g_fc_prev_sel) {
        if (g_fc_tap_age < 20) { g_fc_active = !g_fc_active; g_fc_inited = 0; g_fc_ang_cap = 0; g_fc_tap_age = 1000000; }
        else g_fc_tap_age = 0;
    }
    g_fc_prev_sel = select_held;
    if (!g_fc_active) return;

    float *eye = (float *)MHFU_CAM_EYE;
    float *target = (float *)MHFU_CAM_VIEW_EYE;
    float offset_x=*(float*)MHFU_CAM_OFFSET, offset_y=*(float*)(MHFU_CAM_OFFSET+4), offset_z=*(float*)(MHFU_CAM_OFFSET+8);
    int village = (offset_x==0.0f && offset_y==0.0f && offset_z==0.0f);   /* quest uses the offset cell */

    if (!g_fc_inited) {
        /* seed position: village flies the eye cell; quest flies the orbit pivot */
        float *source = village ? eye : (float *)MHFU_CAM_PIVOT;
        g_fc_pivot[0]=source[0]; g_fc_pivot[2]=source[2];
        g_fc_height = eye[1];
        if (village) {
            float delta_x=target[0]-eye[0], delta_y=target[1]-eye[1], delta_z=target[2]-eye[2];
            g_fc_yaw   = atan2f(delta_x, delta_z);
            g_fc_pitch = atan2f(delta_y, sqrtf(delta_x*delta_x+delta_z*delta_z));
        } else {
            g_fc_yaw   = atan2f(-offset_x, -offset_z);
            g_fc_pitch = atan2f(-offset_y, sqrtf(offset_x*offset_x+offset_z*offset_z));
        }
        g_fc_inited = 1;
    }

    if (buttons & PSP_CTRL_LEFT)  g_fc_yaw   -= g_fc_rot_spd;
    if (buttons & PSP_CTRL_RIGHT) g_fc_yaw   += g_fc_rot_spd;
    if (buttons & PSP_CTRL_UP)    g_fc_pitch += g_fc_rot_spd;
    if (buttons & PSP_CTRL_DOWN)  g_fc_pitch -= g_fc_rot_spd;
    if (g_fc_pitch >  1.4f) g_fc_pitch =  1.4f;
    if (g_fc_pitch < -1.4f) g_fc_pitch = -1.4f;

    float cos_pitch=cosf(g_fc_pitch), sin_pitch=sinf(g_fc_pitch);
    float cos_yaw=cosf(g_fc_yaw),   sin_yaw=sinf(g_fc_yaw);
    float forward=((int)pad.Ly - 128)/128.0f;
    float strafe=((int)pad.Lx - 128)/128.0f;
    if (forward>-0.12f && forward<0.12f) forward=0;
    if (strafe>-0.12f && strafe<0.12f) strafe=0;
    g_fc_pivot[0]+=(sin_yaw*forward + cos_yaw*strafe)*g_fc_move_spd;
    g_fc_pivot[2]+=(cos_yaw*forward - sin_yaw*strafe)*g_fc_move_spd;
    if (buttons & PSP_CTRL_RTRIGGER) g_fc_height+=g_fc_move_spd;
    if (buttons & PSP_CTRL_LTRIGGER) g_fc_height-=g_fc_move_spd;

    /* the quest's eye comes from the orbit pipeline (injections 1 and 3) */
    if (village) { eye[0]=g_fc_pivot[0]; eye[1]=g_fc_height; eye[2]=g_fc_pivot[2]; }

    /* from the live eye cell, so it matches the rendered eye in both modes */
    float look_distance=g_fc_look_dist;
    target[0]=eye[0]+cos_pitch*sin_yaw*look_distance; target[1]=eye[1]+sin_pitch*look_distance; target[2]=eye[2]+cos_pitch*cos_yaw*look_distance;
}

/* injection 3: eye_y = our height + the rotated offset's y. */
static void mhfu_lua_cam_eye_y_c(uint32_t s4base, uint32_t player)
{
    if (!g_fc_active) return;
    float *eye_y = (float *)(s4base + MHFU_CAM_ORBIT_EYE + 4);
    float player_y = *(float *)(player + MHFU_ENTITY_POSITION + 4);
    *eye_y = g_fc_height + (*eye_y - player_y);
}

/* injection 1, quest only: our position into the orbit pivot, and the orbit
 * angles frozen so the d-pad (aim, injection 4) does not also orbit the eye. */
static void mhfu_lua_cam_orbit_c(uint32_t cam_sp, uint32_t player)
{
    (void)player;
    if (!g_fc_active) return;
    float *angles = (float *)(cam_sp + MHFU_CAM_ORBIT_FRAME_ANGLES);
    float *pivot = (float *)MHFU_CAM_PIVOT;
    if (!g_fc_ang_cap) {                 /* capture orbit-angle seed once */
        g_fc_ang_seed[0]=angles[0]; g_fc_ang_seed[1]=angles[1]; g_fc_ang_seed[2]=angles[2];
        g_fc_ang_cap = 1;
    }
    pivot[0]=g_fc_pivot[0]; pivot[2]=g_fc_pivot[2];
    angles[0]=g_fc_ang_seed[0]; angles[1]=g_fc_ang_seed[1]; angles[2]=g_fc_ang_seed[2];
}

/* injection 1 stub; replays addiu v1,sp,0x180 and addiu v0,sp,0x17C. */
static int build_orbit_stub(uint32_t *words)
{
    int word_count=0;
    words[word_count++] = mips_move (MIPS_REG_T0, MIPS_REG_SP);
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, (int16_t)-0x20);
    words[word_count++] = mips_sw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_T0, 0x14, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A1, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A0, 0x0C, MIPS_REG_SP);
    words[word_count++] = mips_move (MIPS_REG_A0, MIPS_REG_T0);
    words[word_count++] = mips_move (MIPS_REG_A1, MIPS_REG_S3);
    words[word_count++] = mips_jal  ((uint32_t)(uintptr_t)&mhfu_lua_cam_orbit_c);
    words[word_count++] = MIPS_NOP;
    words[word_count++] = mips_lw   (MIPS_REG_A0, 0x0C, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_A1, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_T0, 0x14, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, 0x20);
    words[word_count++] = mips_addiu(MIPS_REG_V1, MIPS_REG_SP, 0x180);
    words[word_count++] = mips_j    (MHFU_CAM_ORBIT_INPUTS_RESUME);
    words[word_count++] = mips_addiu(MIPS_REG_V0, MIPS_REG_SP, 0x17C);
    while (word_count < 20) words[word_count++] = MIPS_NOP;
    return word_count;
}

/* injection 3 stub */
static int build_eye_y_stub(uint32_t *words)
{
    int word_count=0;
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, (int16_t)-0x20);
    words[word_count++] = mips_sw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A0, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A1, 0x14, MIPS_REG_SP);
    words[word_count++] = ENC_SWC1_F0_SP_1C;
    words[word_count++] = ENC_SWC1_F1_S4_44;
    words[word_count++] = mips_move (MIPS_REG_A0, MIPS_REG_S4);
    words[word_count++] = mips_move (MIPS_REG_A1, MIPS_REG_S3);
    words[word_count++] = mips_jal  ((uint32_t)(uintptr_t)&mhfu_lua_cam_eye_y_c);
    words[word_count++] = MIPS_NOP;
    words[word_count++] = ENC_LWC1_F0_SP_1C;
    words[word_count++] = mips_lw   (MIPS_REG_A0, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_A1, 0x14, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, 0x20);
    words[word_count++] = ENC_LWC1_F1_S4_58;
    words[word_count++] = mips_j    (MHFU_CAM_EYE_Y_STORE_RESUME);
    words[word_count++] = MIPS_NOP;
    while (word_count < 20) words[word_count++] = MIPS_NOP;
    return word_count;
}

/* injection 4 stub: calls mhfu_lua_cam_target_c, then replays the displaced prologue. */
static int build_view_dir_stub(uint32_t *words)
{
    int word_count=0;
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, (int16_t)-0x20);
    words[word_count++] = mips_sw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A0, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A1, 0x14, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A2, 0x0C, MIPS_REG_SP);
    words[word_count++] = mips_sw   (MIPS_REG_A3, 0x08, MIPS_REG_SP);
    words[word_count++] = mips_jal  ((uint32_t)(uintptr_t)&mhfu_lua_cam_target_c);
    words[word_count++] = MIPS_NOP;
    words[word_count++] = mips_lw   (MIPS_REG_A0, 0x10, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_A1, 0x14, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_A2, 0x0C, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_A3, 0x08, MIPS_REG_SP);
    words[word_count++] = mips_lw   (MIPS_REG_RA, 0x18, MIPS_REG_SP);
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, 0x20);
    words[word_count++] = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, (int16_t)-0x70);  /* displaced 0 */
    words[word_count++] = mips_sw   (MIPS_REG_RA, 0x0C, MIPS_REG_SP);            /* displaced 1 */
    words[word_count++] = mips_j    (MHFU_CAM_VIEW_DIR_RESUME);
    words[word_count++] = MIPS_NOP;
    while (word_count < 20) words[word_count++] = MIPS_NOP;
    return word_count;
}

/* Not called: its double-tap SELECT toggle collides with monster_nameplates. To
 * restore freecam, call it from lua_host_init (queued for the JIT-cold window) and
 * give one of the two another toggle. */
__attribute__((unused))
static int freecam_install(void)
{
    if (g_orbit_stub) return 0;
    uint32_t *orbit_words = mhfu_cave_alloc(20);
    if (!orbit_words) { mhfu_log("[freecam] cave exhausted (1)"); return -1; }
    build_orbit_stub(orbit_words); mhfu_hook_flush_caches(); g_orbit_stub = orbit_words;
    uint32_t orbit_first_word = mips_addiu(MIPS_REG_V1, MIPS_REG_SP, 0x180);
    uint32_t orbit_second_word = mips_addiu(MIPS_REG_V0, MIPS_REG_SP, 0x17C);
    mhfu_hook_rc_t orbit_first = mhfu_hook_word_when_quiet(MHFU_CAM_ORBIT_INPUTS+0, orbit_first_word, mips_j((uint32_t)(uintptr_t)orbit_words), "freecam");
    mhfu_hook_rc_t orbit_second = mhfu_hook_word_when_quiet(MHFU_CAM_ORBIT_INPUTS+4, orbit_second_word, MIPS_NOP, "freecam");

    uint32_t *eye_y_words = mhfu_cave_alloc(20);
    if (!eye_y_words) { mhfu_log("[freecam] cave exhausted (3)"); return -1; }
    build_eye_y_stub(eye_y_words); mhfu_hook_flush_caches(); g_eye_y_stub = eye_y_words;
    mhfu_hook_rc_t eye_y_first = mhfu_hook_word_when_quiet(MHFU_CAM_EYE_Y_STORE+0, ENC_SWC1_F1_S4_44, mips_j((uint32_t)(uintptr_t)eye_y_words), "freecam");
    mhfu_hook_rc_t eye_y_second = mhfu_hook_word_when_quiet(MHFU_CAM_EYE_Y_STORE+4, ENC_LWC1_F1_S4_58, MIPS_NOP, "freecam");

    uint32_t *view_dir_words = mhfu_cave_alloc(20);
    if (!view_dir_words) { mhfu_log("[freecam] cave exhausted (4)"); return -1; }
    build_view_dir_stub(view_dir_words); mhfu_hook_flush_caches(); g_view_dir_stub = view_dir_words;
    uint32_t view_dir_first_word = mips_addiu(MIPS_REG_SP, MIPS_REG_SP, (int16_t)-0x70);
    uint32_t view_dir_second_word = mips_sw(MIPS_REG_RA, 0x0C, MIPS_REG_SP);
    mhfu_hook_rc_t view_dir_first = mhfu_hook_word_when_quiet(MHFU_CAM_VIEW_DIR+0, view_dir_first_word, mips_j((uint32_t)(uintptr_t)view_dir_words), "freecam");
    mhfu_hook_rc_t view_dir_second = mhfu_hook_word_when_quiet(MHFU_CAM_VIEW_DIR+4, view_dir_second_word, MIPS_NOP, "freecam");

    mhfu_log("[freecam] queued: orbit@0x%08X(%d,%d) eyeY@0x%08X(%d,%d) lookdir@0x%08X(%d,%d)",
             MHFU_CAM_ORBIT_INPUTS,(int)orbit_first,(int)orbit_second, MHFU_CAM_EYE_Y_STORE,(int)eye_y_first,(int)eye_y_second, MHFU_CAM_VIEW_DIR,(int)view_dir_first,(int)view_dir_second);
    return (orbit_first==MHFU_HOOK_OK&&orbit_second==MHFU_HOOK_OK&&eye_y_first==MHFU_HOOK_OK&&eye_y_second==MHFU_HOOK_OK
            &&view_dir_first==MHFU_HOOK_OK&&view_dir_second==MHFU_HOOK_OK) ? 0 : -1;
}
