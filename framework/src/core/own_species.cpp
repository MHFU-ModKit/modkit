/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * The second species number (mhfu/own_species.h). The number is written to ENTITY.SPECIES as any
 * other; ENTITY.FAMILY holds whose code it runs, and the loads that must test that read it
 * (own_species_sites.inc, made by `mhfu own-species`). Its entities also get a vtable of their
 * own, so what swaps a slot of the family's leaves theirs alone, and the other way round.
 *
 * Everything is written from the overlay loader's postfix, chunk by chunk, while the code is cold:
 * the loads of the module the chunk belongs to, then the rows of its tables once both are there,
 * then the number's own words over them.
 */
#include <string.h>

#include "mhfu/call.h"
#include "mhfu/hooks.h"
#include "mhfu/inject.h"
#include "mhfu/log.h"
#include "mhfu/memory.h"
#include "mhfu/mips.h"
#include "mhfu/own_species.h"
#include "internal.h"
#include "xram.h"
#include "addresses.gen.h"
#include "hooks.gen.h"
#include "own_species_stubs.h"

typedef struct {
    uint32_t address;          /* the row of species 0 */
    uint32_t stride;
} own_table_t;

typedef struct {
    uint32_t address;
    uint32_t word;             /* the game's: a lui or addiu that forms EM75_VOLUME_SETS */
} own_word_t;

#include "own_species_sites.inc"

#define OWNER "mhfu_own"
#define HEADER_BYTES 0x40u
/* lbu rt, ENTITY.SPECIES(rs), and the bits that are neither register */
#define LOAD_MASK 0xFC00FFFFu
#define LOAD_WORD (0x90000000u | MHFU_ENTITY_SPECIES)
#define FAMILY_LOAD_WORD (0x90000000u | MHFU_ENTITY_FAMILY)
#define PATH_BYTES 160
#define VTABLE_WORDS (MHFU_MONSTER_VTABLE_SIZE / 4)
/* the VRAM pool the mesh blocks come from */
#define VRAM_BYTES 0x200000u

enum { GAME_TASK, GAME_SUB, FAMILY_EM, MODULES };

typedef struct {
    const char     *name;
    const uint32_t *loads;
    int             count;
} module_t;

#define LOADS(list) list, (int)(sizeof(list) / sizeof(list[0]))
static const module_t k_modules[MODULES] = {
    {"game_task.ovl", LOADS(k_game_task_loads)},
    {"game_sub.ovl", LOADS(k_game_sub_loads)},
    {OWN_FAMILY_OVERLAY, LOADS(k_em_loads)},
};

/* Where a module lies, from its header chunk; end 0 while it is not there. */
typedef struct {
    uint32_t start, end;
    uint32_t landed;     /* where its last chunk read ends */
    uint8_t  patching;
} region_t;

static region_t  g_region[MODULES];
/* what the family's overlay in memory was patched with, 0: its own */
static uint32_t  g_live_attacks, g_live_sets;
static uint8_t   g_family[256];      /* number -> the species whose code it runs, for the stubs */
static uint8_t   g_group[] = {MHFU_OWN_SPECIES_FAMILY, MHFU_OWN_SPECIES, 0xFF};
static char      g_path[PATH_BYTES];
static const own_map_t k_choose_map = {g_family, MIPS_REG_A0, MHFU_SPECIES_OVERLAY_FILE};
static const own_map_t k_size_map = {g_family, MIPS_REG_A1, 0};
static const mhfu_hook_id_t k_size_rows[] = {MHFU_HOOK_OWN_SIZE_ROLL, MHFU_HOOK_OWN_SIZE_SLAIN,
                                             MHFU_HOOK_OWN_SIZE_KILL,
                                             MHFU_HOOK_OWN_SIZE_CAPTURE};
#define SIZE_ROWS ((int)(sizeof k_size_rows / sizeof k_size_rows[0]))
static uint32_t *g_choose, *g_build[2], *g_size[SIZE_ROWS];
static uint8_t   g_claimed;
static uint8_t   g_refused;
static uint8_t   g_boot_rows;
static uint8_t   g_listed;
static uint32_t  g_mesh;             /* the model file's mesh bytes, 0: unreadable */
/* the family's address, then the copy of its vtable */
static uint32_t  g_vtable[1 + VTABLE_WORDS] __attribute__((aligned(16)));
static own_family_t g_family_map = {g_family, MHFU_OWN_SPECIES, 0};
static mhfu_own_tables_t g_tables;
static uint8_t   g_has_tables;
static uint32_t  g_handle;           /* what the number's attacks take, read by the stub */
static const own_attacks_t k_attack_map = {&g_handle, MHFU_OWN_SPECIES};
static uint32_t *g_attacks;

extern "C" int mhfu_own_species_family(int number)
{
    return g_claimed && number == MHFU_OWN_SPECIES ? MHFU_OWN_SPECIES_FAMILY : number;
}

extern "C" uint32_t mhfu_own_species_class(uint32_t vtable)
{
    return g_claimed && vtable == (uint32_t)(uintptr_t)&g_vtable[1] ? g_vtable[0] : vtable;
}

extern "C" void mhfu_own_species_note_quest(int listed) { g_listed = listed != 0; }

extern "C" int mhfu_own_species_listed(void) { return g_claimed && g_listed; }

static void copy_vtable(void)
{
    g_vtable[0] = MHFU_TIGREX_VTABLE;
    for (uint32_t word = 0; word < VTABLE_WORDS; word++)
        g_vtable[1 + word] = mhfu_hook_original(MHFU_TIGREX_VTABLE + 4 * word);
    g_family_map.vtable = (uint32_t)(uintptr_t)&g_vtable[1];
}

static int install_stub(mhfu_hook_id_t id, uint32_t *at, int words, const void *inputs)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .at = at, .cap = words,
                                       .inputs = inputs};
    return mhfu_hook_install(id, &target) == MHFU_HOOK_OK;
}

/* The EBOOT rows, all written: the overlay choice, the save adder and the size lists. */
static int eboot_landed(void)
{
    static const mhfu_hook_id_t k_rows[] = {MHFU_HOOK_OWN_CHOOSE_CALL,
                                            MHFU_HOOK_OWN_CHOOSE_JUMP, MHFU_HOOK_OWN_SAVE};
    for (const mhfu_hook_id_t id : k_rows)
        if (mhfu_hook_pristine(id, 0)) return 0;
    for (const mhfu_hook_id_t id : k_size_rows)
        if (mhfu_hook_pristine(id, 0)) return 0;
    return 1;
}

/* What QUEST_SAVE_ADD adds by species: all 0 for a claimed number while it runs, back after, so
 * the save, the milestones and the size records never see it, and the rewards after it do. */
static const uint16_t k_save_columns[] = {MHFU_QUEST_SIZE_MAX, MHFU_QUEST_SIZE_MIN,
                                          MHFU_QUEST_KILLS, MHFU_QUEST_CAPTURES};
#define SAVE_COLUMNS (sizeof k_save_columns / sizeof k_save_columns[0])
static uint16_t g_kept[SAVE_COLUMNS];

static uint32_t save_cell(uint32_t column)
{
    return mhfu_mem_read_u32(MHFU_QUEST_PTR) + k_save_columns[column] + 2 * MHFU_OWN_SPECIES;
}

static void save_pre(mhfu_regs_t *)
{
    for (uint32_t column = 0; column < SAVE_COLUMNS; column++) {
        g_kept[column] = mhfu_mem_read_u16(save_cell(column));
        mhfu_mem_write_u16(save_cell(column), 0);
    }
}

static void save_post(mhfu_regs_t *)
{
    for (uint32_t column = 0; column < SAVE_COLUMNS; column++)
        mhfu_mem_write_u16(save_cell(column), g_kept[column]);
}

/* The effect took the family's model slot (or none); one of a claimed number's takes its own. */
static void effect_post(mhfu_regs_t *regs)
{
    const uint32_t effect = regs->v0;
    if (!effect || mhfu_mem_read_u8(regs->s1 + MHFU_ENTITY_SPECIES) != MHFU_OWN_SPECIES) return;
    const uint32_t table = mhfu_mem_read_u32(MHFU_RESOURCE_TABLE);
    const int own = (int8_t)mhfu_call(MHFU_MODEL_FILE_SLOT, table, MHFU_OWN_SPECIES);
    if (own < 0) return;
    const int moved = own
                      - (uint8_t)mhfu_call(MHFU_MODEL_FILE_SLOT, table, MHFU_OWN_SPECIES_FAMILY);
    /* offset in the effect, bytes a model slot */
    static const uint16_t k_blocks[][2] = {{MHFU_MODEL_EFFECT_SLOT_BLOCK_A, 0x20},
                                           {MHFU_MODEL_EFFECT_SLOT_BLOCK_B, 0x140},
                                           {MHFU_MODEL_EFFECT_SLOT_BLOCK_C, 0x10}};
    for (const auto &block : k_blocks)
        mhfu_mem_write_u32(effect + block[0],
                           mhfu_mem_read_u32(effect + block[0]) + moved * block[1]);
}

static int install_save(void)
{
    const mhfu_hook_target_t target = {.owner = OWNER, .pre = save_pre, .post = save_post};
    return mhfu_hook_install(MHFU_HOOK_OWN_SAVE, &target) == MHFU_HOOK_OK;
}

static void refuse(uint32_t address, uint32_t word)
{
    if (!g_refused)
        mhfu_log("[own] 0x%02X refused: 0x%08lx holds 0x%08lx", MHFU_OWN_SPECIES,
                 (unsigned long)address, (unsigned long)word);
    g_refused = 1;
}

static int within(uint32_t address, uint32_t start, uint32_t bytes)
{
    return address - start < bytes;
}

/* The loads of module inside the chunk, all checked before one is written. */
static int patch_loads(const module_t *module, uint32_t chunk, uint32_t bytes)
{
    for (int index = 0; index < module->count; index++) {
        const uint32_t address = module->loads[index];
        if (!within(address, chunk, bytes)) continue;
        const uint32_t word = mhfu_mem_read_u32(address);
        if ((word & LOAD_MASK) != LOAD_WORD && (word & LOAD_MASK) != FAMILY_LOAD_WORD) {
            refuse(address, word);
            return 0;
        }
    }
    int patched = 0;
    for (int index = 0; index < module->count; index++) {
        const uint32_t address = module->loads[index];
        if (!within(address, chunk, bytes)) continue;
        const uint32_t word = mhfu_mem_read_u32(address);
        mhfu_smc_patch_word(address, (word & 0xFFFF0000u) | MHFU_ENTITY_FAMILY);
        patched++;
    }
    if (patched)
        mhfu_log("[own] 0x%02X: %d loads in %s", MHFU_OWN_SPECIES, patched, module->name);
    return 1;
}

/* The word of a pair that forms target in place of EM75_VOLUME_SETS. */
static uint32_t aimed_at(uint32_t word, uint32_t target)
{
    const int upper = word >> 26 == 0x0F;   /* lui */
    return (word & 0xFFFF0000u) | (uint16_t)(upper ? (target + 0x8000u) >> 16 : target);
}

/* Every pair word of the chunk as the game has it; 0 refuses. */
static int sets_known(uint32_t chunk, uint32_t bytes)
{
    for (const own_word_t &pair : k_set_words) {
        if (!within(pair.address, chunk, bytes)) continue;
        const uint32_t word = mhfu_mem_read_u32(pair.address);
        if (word == pair.word) continue;
        refuse(pair.address, word);
        return 0;
    }
    return 1;
}

/* The game's set pointers inside the chunk, at the start of table. */
static void copy_sets(uint32_t table, uint32_t chunk, uint32_t bytes)
{
    for (uint32_t set = 0; set < MHFU_EM75_VOLUME_SETS_COUNT; set++) {
        const uint32_t at = MHFU_EM75_VOLUME_SETS + 4 * set;
        if (within(at, chunk, bytes))
            mhfu_mem_write_u32(table + 4 * set, mhfu_mem_read_u32(at));
    }
}

/* The family's overlay forms the address of the number's set table instead of its own, and that
 * table begins with its sets. */
static void patch_sets(uint32_t chunk, uint32_t bytes)
{
    if (!g_live_sets) return;
    for (const own_word_t &pair : k_set_words)
        if (within(pair.address, chunk, bytes))
            mhfu_smc_patch_word(pair.address, aimed_at(pair.word, g_live_sets));
    copy_sets(g_live_sets, chunk, bytes);
}

static uint32_t own_file(void) { return MHFU_OWN_SPECIES + MHFU_MONSTER_PAC + MHFU_ENGINE_SKEW; }

/* The handle the attack stub gives: the word the loaded overlay was patched for. */
static void set_handle(void)
{
    g_handle = g_live_attacks && !mhfu_inject_refused(own_file()) ? g_live_attacks
                                                                  : MHFU_EM75_ATTACK_HANDLE;
}

/* One table word of the number, once game_task has landed past the family's row. */
static void put_word(uint32_t own, uint32_t value, uint32_t family, uint32_t row_end)
{
    if (g_region[GAME_TASK].landed < row_end) return;
    mhfu_mem_write_u32(own, value ? value : mhfu_mem_read_u32(family));
}

/* The number's table words: its own, or the family's where it has none or its model is refused. */
static void write_tables(void)
{
    if (!g_has_tables) return;
    static const mhfu_own_tables_t k_none = {};
    const mhfu_own_tables_t &use = mhfu_inject_refused(own_file()) ? k_none : g_tables;
    const uint32_t own = MHFU_SPECIES_TABLE + MHFU_OWN_SPECIES * MHFU_SPECIES_STRIDE;
    const uint32_t family = MHFU_SPECIES_TABLE + MHFU_OWN_SPECIES_FAMILY * MHFU_SPECIES_STRIDE;
    const uint32_t list = MHFU_ACTION_LISTS + 4 * MHFU_OWN_SPECIES_FAMILY;
    put_word(own + MHFU_SPECIES_HURTBOX_SET, use.hurtboxes, family + MHFU_SPECIES_HURTBOX_SET,
             family + MHFU_SPECIES_STRIDE);
    put_word(own + MHFU_SPECIES_HITZONE_STATES, use.hitzones,
             family + MHFU_SPECIES_HITZONE_STATES, family + MHFU_SPECIES_STRIDE);
    put_word(own + MHFU_SPECIES_MOVEMENT, use.movement, family + MHFU_SPECIES_MOVEMENT,
             family + MHFU_SPECIES_STRIDE);
    put_word(MHFU_ACTION_LISTS + 4 * MHFU_OWN_SPECIES, use.actions, list, list + 4);
    set_handle();
}

static const mhfu_hook_id_t k_overlay_rows[] = {MHFU_HOOK_OWN_FAMILY_BUILD,
                                                MHFU_HOOK_OWN_FAMILY_WAVE,
                                                MHFU_HOOK_OWN_EFFECT,
                                                MHFU_HOOK_OWN_ATTACKS};

/* The stubs a chunk of an overlay gets, before a load that reads what they write: 0 when one is
 * refused. */
static int install_overlay_stubs(uint32_t chunk, uint32_t bytes)
{
    for (const mhfu_hook_id_t id : k_overlay_rows) {
        const uint32_t site = mhfu_hook_address(id, 0);
        if (!within(site, chunk, bytes) || (id == MHFU_HOOK_OWN_ATTACKS && !g_live_attacks))
            continue;
        const mhfu_hook_target_t effect = {.owner = OWNER, .post = effect_post};
        int landed;
        if (id == MHFU_HOOK_OWN_EFFECT)
            landed = mhfu_hook_install(id, &effect) == MHFU_HOOK_OK;
        else if (id == MHFU_HOOK_OWN_ATTACKS)
            landed = install_stub(id, g_attacks, OWN_ATTACK_WORDS, &k_attack_map);
        else
            landed = install_stub(id, g_build[id == MHFU_HOOK_OWN_FAMILY_WAVE], OWN_FAMILY_WORDS,
                                  &g_family_map);
        if (landed) continue;
        refuse(site, mhfu_mem_read_u32(site));
        return 0;
    }
    return 1;
}

/* The family's row becomes the own number's. In the species groups both name one list instead:
 * the quest's kill sum takes the group of the quest's first species. */
static void copy_row(const own_table_t *table)
{
    const uint32_t own_row = table->address + MHFU_OWN_SPECIES * table->stride;
    const uint32_t family_row = table->address + MHFU_OWN_SPECIES_FAMILY * table->stride;
    if (table->address == MHFU_SPECIES_GROUPS) {
        mhfu_mem_write_u32(own_row, (uint32_t)(uintptr_t)g_group);
        mhfu_mem_write_u32(family_row, (uint32_t)(uintptr_t)g_group);
        return;
    }
    for (uint32_t offset = 0; offset < table->stride; offset++)
        mhfu_mem_write_u8(own_row + offset, mhfu_mem_read_u8(family_row + offset));
}

/* The module's tables whose family row the chunk completes. */
static void copy_rows(const region_t *region, uint32_t chunk, uint32_t bytes)
{
    for (const own_table_t &table : k_tables) {
        const uint32_t last = table.address
                              + (MHFU_OWN_SPECIES_FAMILY + 1u) * table.stride - 1u;
        if (within(table.address, region->start, region->end - region->start)
            && within(last, chunk, bytes))
            copy_row(&table);
    }
}

/* BOOT.BIN lies below the overlays and stays: once a game start. */
static void copy_boot_rows(uint32_t overlays)
{
    if (g_boot_rows) return;
    g_boot_rows = 1;
    for (const own_table_t &table : k_tables)
        if (table.address < overlays) copy_row(&table);
}

/* The mesh block of the model PAC at path, as the game sizes it from the file (PMO header 0x08 less
 * 0x34, the PAC's second entry); 0 when it cannot be read or is no model. */
static uint32_t mesh_bytes(const char *path)
{
    uint32_t pac[5], pmo[14];
    if (!mhfu_xram_read_at(path, 0, pac, sizeof pac) || pac[0] < 2 || !pac[3]
        || !mhfu_xram_read_at(path, pac[3], pmo, sizeof pmo))
        return 0;
    const uint32_t end = pmo[2], start = pmo[13];
    return end > start && end - start <= VRAM_BYTES ? end - start : 0;
}

/* The number's mesh block word, once its chunk is in: the file's, never less than the family's. */
static void size_mesh(uint32_t chunk, uint32_t bytes)
{
    const uint32_t own = MHFU_SPECIES_MESH_SIZES + 4 * MHFU_OWN_SPECIES;
    const uint32_t family = MHFU_SPECIES_MESH_SIZES + 4 * MHFU_OWN_SPECIES_FAMILY;
    if (!within(own, chunk, bytes) || !within(family, chunk, bytes)) return;
    const uint32_t floor = mhfu_mem_read_u32(family);
    const uint32_t word = g_mesh > floor ? g_mesh : floor;
    mhfu_mem_write_u32(own, word);
    mhfu_log("[own] 0x%02X: mesh block 0x%X", MHFU_OWN_SPECIES, (unsigned)word);
}

/* A header chunk: its module lies there now, whatever it overlaps does not. */
static void note_header(uint32_t chunk)
{
    const uint32_t end = chunk + HEADER_BYTES + mhfu_mem_read_u32(chunk + 12)
                         + mhfu_mem_read_u32(chunk + 16);
    char name[32];
    for (int index = 0; index < 31; index++)
        name[index] = (char)mhfu_mem_read_u8(chunk + 32 + index);
    name[31] = 0;
    for (int module = 0; module < MODULES; module++) {
        region_t *region = &g_region[module];
        if (region->end && chunk < region->end && region->start < end) region->end = 0;
        if (strcmp(name, k_modules[module].name) != 0) continue;
        region->start = chunk;
        region->end = end;
        /* a game_task loaded before the claim makes monsters with no family byte */
        const region_t *task = &g_region[GAME_TASK];
        region->patching = g_claimed && !g_refused && eboot_landed()
                           && (module == GAME_TASK || !task->end || task->patching);
        region->landed = chunk;
        if (module != FAMILY_EM) continue;
        g_live_attacks = g_tables.attacks;   /* both for as long as this load stays */
        g_live_sets = g_tables.sets;
        set_handle();
    }
}

extern "C" void mhfu_own_species_chunk(uint32_t chunk, uint32_t bytes)
{
    if (bytes >= HEADER_BYTES && mhfu_mem_read_u32(chunk) == MHFU_OVERLAY_MAGIC)
        note_header(chunk);
    for (int module = 0; module < MODULES; module++) {
        region_t *region = &g_region[module];
        if (g_refused || !region->patching || !region->end || chunk >= region->end
            || chunk + bytes <= region->start)
            continue;
        region->landed = chunk + bytes;
        if (module == FAMILY_EM && !sets_known(chunk, bytes)) continue;
        if (!install_overlay_stubs(chunk, bytes)) continue;
        if (!patch_loads(&k_modules[module], chunk, bytes)) continue;
        if (module == FAMILY_EM) patch_sets(chunk, bytes);
        copy_rows(region, chunk, bytes);
        if (module == GAME_TASK) {
            copy_boot_rows(region->start);
            size_mesh(chunk, bytes);
            write_tables();
        }
    }
}

extern "C" int mhfu_own_species_ready(void)
{
    const region_t *task = &g_region[GAME_TASK];
    return g_claimed && !g_refused && task->end && task->patching;
}

extern "C" void mhfu_own_species_loaded(uint32_t file)
{
    if (file != own_file() || !mhfu_own_species_ready()) return;
    if (g_has_tables && mhfu_inject_refused(file))
        mhfu_log("[own] 0x%02X: model refused, the family's tables", MHFU_OWN_SPECIES);
    write_tables();
}

extern "C" int mhfu_own_species_tables(int number, const mhfu_own_tables_t *tables)
{
    if (!g_claimed || number != MHFU_OWN_SPECIES || !tables) return 0;
    const uint32_t given[] = {tables->hurtboxes, tables->hitzones, tables->actions,
                              tables->attacks, tables->sets, tables->movement};
    for (const uint32_t address : given) {
        if (!address || mhfu_mem_valid(address)) continue;
        mhfu_log("[own] 0x%02X: no address 0x%08X, tables as before", MHFU_OWN_SPECIES,
                 (unsigned)address);
        return 0;
    }
    g_tables = *tables;
    g_has_tables = 1;
    const region_t *family = &g_region[FAMILY_EM];
    /* a block written anew holds no sets, and the loaded code may be reading it */
    if (g_tables.sets && family->end && family->patching)
        copy_sets(g_tables.sets, MHFU_EM75_VOLUME_SETS, 4 * MHFU_EM75_VOLUME_SETS_COUNT);
    if (mhfu_own_species_ready()) write_tables();
    return 1;
}

static int install_size_stubs(void)
{
    for (int index = 0; index < SIZE_ROWS; index++) {
        if (!g_size[index]) g_size[index] = mhfu_cave_alloc(OWN_STUB_WORDS);
        if (!g_size[index]
            || !install_stub(k_size_rows[index], g_size[index], OWN_STUB_WORDS, &k_size_map))
            return 0;
    }
    return 1;
}

/* The hooks and the model file a number needs; 0 when one is refused. */
static int set_up(const char *path)
{
    for (int number = 0; number < 256; number++) g_family[number] = (uint8_t)number;
    g_family[MHFU_OWN_SPECIES] = MHFU_OWN_SPECIES_FAMILY;
    if (!g_choose) g_choose = mhfu_cave_alloc(OWN_STUB_WORDS);
    for (int index = 0; index < 2; index++)
        if (!g_build[index]) g_build[index] = mhfu_cave_alloc(OWN_FAMILY_WORDS);
    if (!g_attacks) g_attacks = mhfu_cave_alloc(OWN_ATTACK_WORDS);
    copy_vtable();
    g_handle = MHFU_EM75_ATTACK_HANDLE;
    const uint32_t file = own_file();
    if (!(g_choose && g_build[0] && g_build[1] && g_attacks && mhfu_ai_install_overlay_loaded() == 0
          && install_stub(MHFU_HOOK_OWN_CHOOSE_CALL, g_choose, OWN_STUB_WORDS, &k_choose_map)
          && install_stub(MHFU_HOOK_OWN_CHOOSE_JUMP, g_choose, OWN_STUB_WORDS, &k_choose_map)
          && install_size_stubs() && install_save() && mhfu_inject_register(file, path) == 0))
        return 0;
    /* the number's own file on the disc is another species' rig */
    mhfu_inject_stand_in(file, MHFU_OWN_SPECIES_FAMILY + MHFU_MONSTER_PAC + MHFU_ENGINE_SKEW);
    return 1;
}

extern "C" int mhfu_own_species_claim(mhfu_monster_type_t family, const char *path)
{
    if (!path || !*path || strlen(path) >= PATH_BYTES || g_refused) return 0;
    if ((int)family != MHFU_OWN_SPECIES_FAMILY) {
        mhfu_log("[own] no load list for family 0x%02X", (unsigned)family);
        return 0;
    }
    if (g_claimed) {
        if (strcmp(path, g_path) != 0) return 0;
        g_mesh = mesh_bytes(path);   /* the file may have been built again */
        return MHFU_OWN_SPECIES;
    }
    if (!set_up(path)) return 0;
    g_mesh = mesh_bytes(path);
    strcpy(g_path, path);
    g_claimed = 1;
    mhfu_log("[own] 0x%02X claimed: %s", MHFU_OWN_SPECIES, path);
    return MHFU_OWN_SPECIES;
}
