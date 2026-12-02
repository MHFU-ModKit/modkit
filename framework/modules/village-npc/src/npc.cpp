/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Village NPCs of our own (mhfu/npc.h).
 *
 *   npc_add      stages the PAC in extra RAM and adds a row to the block
 *   chunk        the DATA.BIN chunk that decrypts the lobby's spawn table: the village's rows
 *                plus ours into the block, NPC_SPAWN_ROWS[village] at it
 *   brain pre    the setup call of ours: RESOURCE_TABLE row 16 + kind = its PAC; later: the
 *                face and arrive orders, the turn, the clip speed
 *   brain post   the setup call: head and tail slots, its first clips, placed by the hunter;
 *                every call: not talkable, clip switches and the arrival, the status
 *
 * KIND is 0 at the setup call (NPC_PRE_SETUP copies it in), so ours are told apart there by the
 * row NPC_PRE_SETUP is about to copy, and by INDEX and KIND after. The block lives in partition
 * memory, like the move player's; an NPC is kept past its frame only as SLOT.OBJECT, which every
 * reader checks. */
#include "mhfu/npc.h"
#include "mhfu/call.h"
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "addresses.gen.h"
#include "hooks.gen.h"
#include "internal.h"
#include "npc_logic.h"
#include "xram.h"

#include <pspsysmem.h>
#include <pspthreadman.h>

#define OWNER "mhfu_npc"
#define MAGIC 0x4E504353u        /* 'NPCS' */
#define RESOURCE_ROW0 16         /* NPC_MODEL_SETUP's RESOURCE_TABLE row of kind 0 */
#define RESOURCE_LOADED 2        /* RESOURCE_SLOT.FLAGS */
#define RESOURCE_OURS 0xFFFE     /* RESOURCE_SLOT.FILE_ID: any but free */
#define FRESH_US 250000u         /* the wrapper's last call: some frames at 30 Hz */

typedef struct {
    uint32_t pac;               /* fixed once added */
    float    size, right, ahead;
    uint8_t  character;
    uint8_t  _pad;
    uint16_t roots[NPC_PARTS];  /* each part's first joint */
    npc_play_t play;            /* any thread */
    npc_face_order_t face;
    npc_arrive_order_t arrive;
    volatile float speed;       /* NPC.ANIM_SCALE */
    npc_anim_t anim;            /* the game thread */
    npc_course_t course;
    volatile uint32_t object, seen_us;
    mhfu_npc_status_t status;
} npc_slot_t;

typedef struct {
    uint32_t magic;
    volatile uint32_t count;
    uint8_t  rows[(NPC_SHIPPED + MHFU_NPC_MAX) * NPC_ROW_BYTES];
    uint8_t  home[NPC_HOME_BYTES];   /* every row's HOME */
    npc_slot_t slot[MHFU_NPC_MAX];
} npc_block_t;

static npc_block_t *g_block;

/* Between a setup call's pre and post, on the game thread. */
static struct {
    uint32_t npc;
    int      slot;
    uint8_t  saved[MHFU_RESOURCE_SLOT_SIZE];
} g_setup;

static inline uint8_t  rd8(uint32_t address)  { return *(volatile uint8_t *)address; }
static inline uint16_t rd16(uint32_t address) { return *(volatile uint16_t *)address; }
static inline uint32_t rd32(uint32_t address) { return *(volatile uint32_t *)address; }
static inline float    rdf(uint32_t address)  { return *(volatile float *)address; }
static inline void wr8(uint32_t address, uint8_t value)   { *(volatile uint8_t *)address = value; }
static inline void wr16(uint32_t address, uint16_t value) { *(volatile uint16_t *)address = value; }
static inline void wr32(uint32_t address, uint32_t value) { *(volatile uint32_t *)address = value; }
static inline void wrf(uint32_t address, float value)     { *(volatile float *)address = value; }

static uint32_t now_us(void) { return sceKernelGetSystemTimeLow(); }

/* --- the spawn table ---------------------------------------------------------------------- */

/* Points the village at the block when its table reads as shipped, or refreshes our rows when it
 * already does; nothing otherwise. */
static void patch_table(void)
{
    const uint32_t npc_count = g_block->count;
    const uint32_t rows_cell = MHFU_NPC_SPAWN_ROWS + 4 * NPC_VILLAGE;
    const uint32_t rows = rd32(rows_cell);
    const uint8_t count = rd8(MHFU_NPC_SPAWN_COUNTS + NPC_VILLAGE);
    if (!npc_count) return;
    if (rows != (uint32_t)(uintptr_t)g_block->rows
        && !(rows == MHFU_NPC_SPAWN_ROWS_VILLAGE && count == NPC_SHIPPED))
        return;
    uint8_t chars[MHFU_NPC_MAX];
    float sizes[MHFU_NPC_MAX];
    for (uint32_t slot_index = 0; slot_index < npc_count; slot_index++) {
        chars[slot_index] = g_block->slot[slot_index].character;
        sizes[slot_index] = g_block->slot[slot_index].size;
    }
    const uint8_t *shipped = rows == MHFU_NPC_SPAWN_ROWS_VILLAGE
                                 ? (const uint8_t *)MHFU_NPC_SPAWN_ROWS_VILLAGE
                                 : g_block->rows;
    const uint32_t home = (uint32_t)(uintptr_t)g_block->home;
    int total = npc_rows(g_block->rows, shipped, chars, sizes, (int)npc_count, home);
    wr32(rows_cell, (uint32_t)(uintptr_t)g_block->rows);
    wr8(MHFU_NPC_SPAWN_COUNTS + NPC_VILLAGE, (uint8_t)total);
}

static void on_chunk(uint32_t buf, uint32_t bytes)
{
    if (npc_chunk_patches(buf, bytes, rd32(MHFU_NPC_SPAWN_ROWS + 4 * NPC_VILLAGE),
                          rd8(MHFU_NPC_SPAWN_COUNTS + NPC_VILLAGE)))
        patch_table();
}

/* --- the brain wrapper ---------------------------------------------------------------------- */

static uint32_t resource_row(void)
{
    return rd32(MHFU_RESOURCE_TABLE)
           + (RESOURCE_ROW0 + MHFU_NPC_OWN_KIND) * MHFU_RESOURCE_SLOT_SIZE;
}

/* Our slot of a running NPC, or -1. */
static int slot_of(uint32_t npc, uint16_t index)
{
    if (rd8(npc + MHFU_NPC_KIND) != MHFU_NPC_OWN_KIND) return -1;
    return npc_slot_of(index, g_block->count);
}

/* State 0, before NPC_PRE_SETUP: ours when the row it will copy (NPC.BEHAVIOUR holds the row
 * index, ENTITY.SECTION the stage) is in the block; its model row then gets our PAC. */
static void setup_pre(uint32_t npc)
{
    uint32_t area = mhfu_call(MHFU_STAGE_AREA_INDEX, rd32(MHFU_MAP_MANAGER_PTR), 0,
                              rd16(npc + MHFU_ENTITY_SECTION)) & 0xFFFF;
    if (area >= MHFU_NPC_SPAWN_ROWS_COUNT
        || rd32(MHFU_NPC_SPAWN_ROWS + 4 * area) != (uint32_t)(uintptr_t)g_block->rows)
        return;
    int slot_index = npc_slot_of(rd8(npc + MHFU_NPC_BEHAVIOUR), g_block->count);
    if (slot_index < 0) return;
    uint32_t row = resource_row();
    for (uint32_t byte_index = 0; byte_index < MHFU_RESOURCE_SLOT_SIZE; byte_index++)
        g_setup.saved[byte_index] = rd8(row + byte_index);
    wr16(row + MHFU_RESOURCE_SLOT_FLAGS, RESOURCE_LOADED);
    wr16(row + MHFU_RESOURCE_SLOT_FILE_ID, RESOURCE_OURS);
    wr32(row + MHFU_RESOURCE_SLOT_DATA, g_block->slot[slot_index].pac);
    g_setup.npc = npc;
    g_setup.slot = slot_index;
}

/* YAW here, before the brain's transform reads it, so the turn shows this frame. */
static void turn(uint32_t npc, npc_slot_t *npc_slot)
{
    npc_course_take(&npc_slot->course, &npc_slot->face, &npc_slot->arrive);
    const npc_face_t *face = &npc_slot->course.face;
    if (face->mode == MHFU_NPC_FACE_STILL) return;
    const uint32_t pos = npc + MHFU_ENTITY_POSITION;
    const uint32_t hunter = MHFU_PLAYER_ENTITY + MHFU_ENTITY_POSITION;
    wr16(npc + MHFU_ENTITY_YAW,
         npc_turn(rd16(npc + MHFU_ENTITY_YAW), face, rdf(pos), rdf(pos + 8), rdf(hunter),
                  rdf(hunter + 8), rd16(MHFU_PLAYER_ENTITY + MHFU_ENTITY_YAW)));
}

static void brain_pre(mhfu_regs_t *regs)
{
    const uint32_t npc = regs->a0;
    const uint16_t index = rd16(npc + MHFU_NPC_INDEX);
    if (index < NPC_SHIPPED) return;   /* every NPC the game ships */
    if (rd8(npc + MHFU_NPC_STATE) == 0) {
        setup_pre(npc);
        return;
    }
    int slot_index = slot_of(npc, index);
    if (slot_index < 0) return;
    turn(npc, &g_block->slot[slot_index]);
    /* before the brain advances the clips */
    wrf(npc + MHFU_NPC_ANIM_SCALE, g_block->slot[slot_index].speed);
}

/* entry on clip slots 0..SLOT_COUNT-1 (at most the three parts) over `blend` frames; a part
 * whose stream has no clip there keeps its own, or on a spawn takes the stream's first. */
static void play(uint32_t npc, uint16_t entry, uint8_t blend, int spawn)
{
    const uint32_t pack = rd32(npc + MHFU_ENTITY_ACTION_TABLE);
    uint16_t parts = rd16(npc + MHFU_ENTITY_SLOT_COUNT);
    if (!pack || entry == MHFU_NPC_NONE) return;
    if (parts > NPC_PARTS) parts = NPC_PARTS;
    for (uint32_t part = 0; part < parts; part++) {
        const uint8_t *pack_bytes = (const uint8_t *)pack;
        uint32_t off = spawn ? npc_first_clip(pack_bytes, 2 * part, entry)
                             : npc_clip(pack_bytes, 2 * part, entry);
        if (off)
            mhfu_call(MHFU_CLIP_SET, npc + MHFU_ENTITY_CLIP_BLOCKS, pack + off, 0, blend, part);
    }
}

/* Head and tail, the first clips and the place: the brain has just built the model. */
static void setup_post(uint32_t npc, int slot_index)
{
    npc_slot_t *npc_slot = &g_block->slot[slot_index];
    const uint32_t joints = rd32(npc + MHFU_ENTITY_JOINTS);
    /* CLIP_SET reads part k's first joint from here; the builder leaves only the skeleton's
     * roots, so the tail's is 0 */
    for (int part_index = 1; part_index < NPC_PARTS; part_index++) {
        uint32_t root_cell = npc + MHFU_ENTITY_SLOT_ROOTS + 4 * (part_index - 1);
        if (!rd32(root_cell))
            wr32(root_cell, joints + npc_slot->roots[part_index] * MHFU_JOINT_SIZE);
    }
    if (rd16(npc + MHFU_ENTITY_SLOT_COUNT) > NPC_PARTS)
        wr16(npc + MHFU_ENTITY_SLOT_COUNT, NPC_PARTS);   /* the severed tail has no clip */
    for (int latch_index = 0; latch_index < MHFU_NPC_ANIM_LATCH_COUNT; latch_index++)
        wr8(npc + MHFU_NPC_ANIM_LATCH + latch_index, 1);
    play(npc, npc_anim_spawn(&npc_slot->anim, &npc_slot->play), 0, 1);

    const uint32_t hunter = MHFU_PLAYER_ENTITY + MHFU_ENTITY_POSITION;
    const uint16_t hunter_yaw = rd16(MHFU_PLAYER_ENTITY + MHFU_ENTITY_YAW);
    float x, z;
    npc_hunter_point(rdf(hunter), rdf(hunter + 8), hunter_yaw, npc_slot->right, npc_slot->ahead,
                     &x, &z);
    wrf(npc + MHFU_ENTITY_POSITION, x);
    wrf(npc + MHFU_ENTITY_POSITION + 4, rdf(hunter + 4));
    wrf(npc + MHFU_ENTITY_POSITION + 8, z);
    wr16(npc + MHFU_ENTITY_YAW, hunter_yaw);

    npc_slot->status.frames = 0;
    npc_slot->object = npc;
}

/* Every frame of ours: after the brain, which zeroes BUSY, plays the clips and moves it. */
static void frame(uint32_t npc, npc_slot_t *npc_slot)
{
    wr8(npc + MHFU_NPC_BUSY, 1);
    const uint32_t flags = npc + MHFU_ENTITY_CLIP_BLOCKS + MHFU_CLIP_BLOCK_FLAGS;
    const uint32_t pos = npc + MHFU_ENTITY_POSITION;
    const uint32_t hunter = MHFU_PLAYER_ENTITY + MHFU_ENTITY_POSITION;
    uint16_t entry = npc_frame_entry(&npc_slot->anim, &npc_slot->play, rd16(flags) & 1,
                                     &npc_slot->course, rdf(pos), rdf(pos + 8), rdf(hunter),
                                     rdf(hunter + 8),
                                     rd16(MHFU_PLAYER_ENTITY + MHFU_ENTITY_YAW));
    if (entry != MHFU_NPC_NONE) play(npc, entry, npc_slot->anim.blend, 0);

    mhfu_npc_status_t *status = &npc_slot->status;
    status->frames++;
    status->entry = npc_slot->anim.entry;
    status->playing = (uint8_t)(rd16(flags) & 1);
    status->yaw = rd16(npc + MHFU_ENTITY_YAW);
    status->pos.x = rdf(pos);
    status->pos.y = rdf(pos + 4);
    status->pos.z = rdf(pos + 8);
    const float delta_x = rdf(hunter) - status->pos.x, delta_z = rdf(hunter + 8) - status->pos.z;
    status->dist = sqrtf(delta_x * delta_x + delta_z * delta_z);
    npc_slot->object = npc;
    npc_slot->seen_us = now_us();
}

static void brain_post(mhfu_regs_t *regs)
{
    const uint32_t npc = regs->a0;
    const uint16_t index = rd16(npc + MHFU_NPC_INDEX);
    if (index < NPC_SHIPPED) return;
    if (g_setup.npc == npc) {
        uint32_t row = resource_row();
        for (uint32_t byte_index = 0; byte_index < MHFU_RESOURCE_SLOT_SIZE; byte_index++)
            wr8(row + byte_index, g_setup.saved[byte_index]);
        g_setup.npc = 0;
        if (rd8(npc + MHFU_NPC_STATE) != 0 && slot_of(npc, index) == g_setup.slot)
            setup_post(npc, g_setup.slot);
    }
    int slot_index = slot_of(npc, index);
    if (slot_index >= 0) frame(npc, &g_block->slot[slot_index]);
}

/* --- setup ------------------------------------------------------------------------------------ */

/* Low, as em_vhook's: High lands in the extra-RAM window. */
static int block_init(void)
{
    if (g_block) return 0;
    SceUID blk = sceKernelAllocPartitionMemory(2, OWNER, PSP_SMEM_Low, sizeof(npc_block_t) + 64,
                                               0);
    if (blk < 0) {
        mhfu_log("[%s] partition alloc FAILED (%d)", OWNER, (int)blk);
        return -1;
    }
    uintptr_t block_address = ((uintptr_t)sceKernelGetBlockHeadAddr(blk) + 63) & ~(uintptr_t)63;
    if (block_address + sizeof(npc_block_t) > MHFU_USER_RAM_END) {
        mhfu_log("[%s] block at 0x%08X is in the extra-RAM window - refusing", OWNER,
                 (unsigned)block_address);
        sceKernelFreePartitionMemory(blk);
        return -1;
    }
    volatile uint8_t *bytes = (volatile uint8_t *)block_address;
    for (unsigned byte_index = 0; byte_index < sizeof(npc_block_t); byte_index++)
        bytes[byte_index] = 0;
    g_block = (npc_block_t *)block_address;
    g_block->magic = MAGIC;
    npc_home(g_block->home, (uint32_t)(uintptr_t)g_block->home);
    mhfu_log("[%s] block @0x%08X", OWNER, (unsigned)block_address);
    return 0;
}

/* The brain wrapper on NPC_VTABLE (a data write: any time) and the chunk listener, once. */
static int hooks_init(void)
{
    static int s_done;
    if (s_done) return 0;
    const uint32_t slot = mhfu_hook_address(MHFU_HOOK_NPC_BRAIN, 0);
    if (rd32(slot) != MHFU_NPC_BRAIN) {
        mhfu_log("[%s] NPC_VTABLE's brain is 0x%08X, not NPC_BRAIN - refusing", OWNER,
                 (unsigned)rd32(slot));
        return -1;
    }
    mhfu_wrap_t wrap_spec = {};
    wrap_spec.pre = brain_pre;
    wrap_spec.call = MHFU_NPC_BRAIN;
    wrap_spec.post = brain_post;
    wrap_spec.pc = MHFU_NPC_BRAIN;
    uint32_t wrapper = mhfu_wrap_build(&wrap_spec);
    if (!wrapper) {
        mhfu_log("[%s] no room for the brain wrapper", OWNER);
        return -1;
    }
    const mhfu_hook_target_t target = {.owner = OWNER, .stub = wrapper};
    mhfu_hook_rc_t status = mhfu_hook_install(MHFU_HOOK_NPC_BRAIN, &target);
    if (status != MHFU_HOOK_OK) {
        mhfu_log("[%s] brain swap rc=%d", OWNER, (int)status);
        return -1;
    }
    if (mhfu_ai_on_chunk(on_chunk) != 0) return -1;
    s_done = 1;
    return 0;
}

extern "C" int mhfu_npc_add(const mhfu_npc_spec_t *spec)
{
    if (!spec || !spec->pac || block_init() != 0) return -1;
    const uint32_t slot_index = g_block->count;
    if (slot_index >= MHFU_NPC_MAX) {
        mhfu_log("[%s] full (%d)", OWNER, MHFU_NPC_MAX);
        return -1;
    }
    uint32_t size = 0;
    const uint32_t pac = mhfu_xram_stage_file(spec->pac, &size);
    if (!pac) return -2;
    uint32_t skel_size = 0;
    const uint8_t *pac_bytes = (const uint8_t *)pac;
    const uint32_t skel = npc_pac_sub(pac_bytes, size, MHFU_SKELETON_MAGIC, &skel_size);
    npc_slot_t *npc_slot = &g_block->slot[slot_index];
    if (!skel || npc_part_roots(pac_bytes + skel, skel_size, npc_slot->roots) != 0) {
        mhfu_log("[%s] %s: no skeleton the lobby can build", OWNER, spec->pac);
        return -2;
    }
    npc_slot->pac = pac;
    npc_slot->size = spec->size;
    npc_slot->right = spec->right;
    npc_slot->ahead = spec->ahead;
    npc_slot->character = spec->character;
    npc_slot->face.mode = MHFU_NPC_FACE_STILL;
    npc_slot->face.rate = 0x200;
    npc_slot->anim.then = MHFU_NPC_NONE;
    npc_slot->play.then = MHFU_NPC_NONE;
    npc_slot->speed = 1;
    if (hooks_init() != 0) return -3;
    g_block->count = slot_index + 1;
    patch_table();   /* a lobby already up gets it now */
    mhfu_log("[%s] slot %u: %s (%uB @0x%08X), parts at joints %u/%u/%u", OWNER,
             (unsigned)slot_index, spec->pac, (unsigned)size, (unsigned)pac, npc_slot->roots[0], npc_slot->roots[1],
             npc_slot->roots[2]);
    return (int)slot_index;
}

static npc_slot_t *used(int slot)
{
    return g_block && slot >= 0 && (uint32_t)slot < g_block->count ? &g_block->slot[slot] : 0;
}

extern "C" uint32_t mhfu_npc_object(int slot)
{
    npc_slot_t *npc_slot = used(slot);
    if (!npc_slot) return 0;
    const uint32_t object = npc_slot->object;
    if (!mhfu_mem_valid(object) || !mhfu_mem_valid(object + MHFU_NPC_SIZE - 1)) return 0;
    if (!npc_alive(rd32(object), rd8(object + MHFU_NPC_KIND), rd16(object + MHFU_NPC_INDEX), slot,
                   now_us() - npc_slot->seen_us, FRESH_US))
        return 0;
    return object;
}

extern "C" void mhfu_npc_play(int slot, uint16_t entry, uint8_t blend, uint16_t then)
{
    npc_slot_t *npc_slot = used(slot);
    if (!npc_slot) return;
    npc_slot->play.entry = entry;
    npc_slot->play.blend = blend;
    npc_slot->play.then = then;
    /* last: the frame takes the fields once SEQ moves */
    npc_slot->play.seq = npc_slot->play.seq + 1;
}

extern "C" void mhfu_npc_face(int slot, int mode, float x, float z, uint16_t rate)
{
    npc_slot_t *npc_slot = used(slot);
    if (!npc_slot || mode < MHFU_NPC_FACE_STILL || mode > MHFU_NPC_FACE_HUNTER) return;
    npc_slot->face.x = x;
    npc_slot->face.z = z;
    npc_slot->face.rate = rate;
    npc_slot->face.mode = (uint8_t)mode;
    npc_slot->face.seq = npc_slot->face.seq + 1;   /* last, as play's: it also disarms an arrival */
}

extern "C" void mhfu_npc_arrive(int slot, float dist, uint16_t entry, uint8_t blend,
                                uint16_t then)
{
    npc_slot_t *npc_slot = used(slot);
    if (!npc_slot) return;
    npc_slot->arrive.dist = dist;
    npc_slot->arrive.entry = entry;
    npc_slot->arrive.blend = blend;
    npc_slot->arrive.then = then;
    npc_slot->arrive.face = npc_slot->face.seq;      /* the order it arms: the face given last */
    npc_slot->arrive.seq = npc_slot->arrive.seq + 1;   /* last */
}

extern "C" void mhfu_npc_speed(int slot, float scale)
{
    npc_slot_t *npc_slot = used(slot);
    if (npc_slot) npc_slot->speed = npc_speed(scale);
}

extern "C" int mhfu_npc_status(int slot, mhfu_npc_status_t *out)
{
    npc_slot_t *npc_slot = used(slot);
    if (!npc_slot || !out) return 0;
    *out = npc_slot->status;
    out->object = mhfu_npc_object(slot);
    return 1;
}
