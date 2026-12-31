/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* own_species.cpp itself over game memory the test owns. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <list>
#include <string>
#include <vector>

#include <map>
#include <set>

#include "../src/core/own_species.cpp"
#include "mhfu/mips.h"

#define ARENA_BASE  0x08800000u   /* noaddr */
#define ARENA_BYTES 0x01800000u

static std::vector<uint8_t> g_arena(ARENA_BYTES);
static std::string g_log;
static std::list<std::vector<uint32_t>> g_caves;   /* each as large as it was asked for */
static int g_overlay_hooks;
static uint32_t g_stand_in[2];

static int cave_words(const uint32_t *at)
{
    for (const std::vector<uint32_t> &cave : g_caves)
        if (cave.data() == at) return (int)cave.size();
    return 0;
}
static uint8_t g_hook_fails, g_inject_fails;
static std::set<int> g_landed;
static mhfu_wrap_fn g_wrap_pre, g_wrap_post;
static std::map<int, std::pair<uint32_t, uint32_t>> g_sites;
#define HOST_PATCHED 0x0C000001u
static std::map<uint32_t, uint32_t> g_originals;   /* words a hook has replaced */
static std::string g_stick;          /* the model file; empty: none */
static uint32_t g_refused_file;
static std::string g_served;
static uint32_t g_served_file;

static mhfu_wrap_fn g_effect;
static int g_slot_own = -1, g_slot_family = -1;   /* MODEL_FILE_SLOT's answers */

static uint8_t *to_host(uint32_t address, uint32_t bytes)
{
    if (address < ARENA_BASE || address - ARENA_BASE > ARENA_BYTES - bytes) return 0;
    return &g_arena[address - ARENA_BASE];
}

#define ACCESS(bits, type)                                                        \
    type mhfu_mem_read_u##bits(uint32_t address)                                  \
    {                                                                             \
        type value = 0; uint8_t *cell = to_host(address, sizeof(value));           \
        if (cell) memcpy(&value, cell, sizeof(value));                            \
        return value;                                                             \
    }                                                                             \
    void mhfu_mem_write_u##bits(uint32_t address, type value)                     \
    {                                                                             \
        uint8_t *cell = to_host(address, sizeof(value));                          \
        if (cell) memcpy(cell, &value, sizeof(value));                            \
    }
ACCESS(8, uint8_t)
ACCESS(16, uint16_t)
ACCESS(32, uint32_t)

void mhfu_log(const char *fmt, ...)
{
    char line[256];
    va_list arguments;
    va_start(arguments, fmt);
    vsnprintf(line, sizeof(line), fmt, arguments);
    va_end(arguments);
    g_log += line;
    g_log += "\n";
}

extern "C" uint32_t mhfu_call(uint32_t address, uint32_t a0, uint32_t a1, uint32_t, uint32_t,
                              uint32_t, uint32_t, uint32_t)
{
    if (address != MHFU_MODEL_FILE_SLOT || a0 != mhfu_mem_read_u32(MHFU_RESOURCE_TABLE)) return 0;
    const int slot = a1 == MHFU_OWN_SPECIES ? g_slot_own : g_slot_family;
    return (uint32_t)slot & 0xFF;
}

extern "C" {
void mhfu_smc_patch_word(uint32_t address, uint32_t word) { mhfu_mem_write_u32(address, word); }
uint32_t *mhfu_cave_alloc(int insn_count)
{
    g_caves.emplace_back(insn_count);
    return g_caves.back().data();
}
void mhfu_hook_flush_caches(void) {}
uint32_t mhfu_hook_original(uint32_t address)
{
    return g_originals.count(address) ? g_originals[address] : mhfu_mem_read_u32(address);
}
int mhfu_ai_install_overlay_loaded(void) { g_overlay_hooks++; return 0; }
void mhfu_inject_stand_in(uint32_t file, uint32_t game_file)
{
    g_stand_in[0] = file;
    g_stand_in[1] = game_file;
}
int mhfu_inject_register(uint32_t file, const char *path)
{
    if (g_inject_fails) return -1;
    g_served_file = file;
    g_served = path;
    return 0;
}
int mhfu_mem_valid(uint32_t address) { return to_host(address, 4) != 0; }
int mhfu_hook_pristine(mhfu_hook_id_t id, uint32_t) { return !g_landed.count(id); }
int mhfu_inject_refused(uint32_t file) { return file == g_refused_file; }
int mhfu_xram_read_at(const char *, uint32_t offset, void *dst, uint32_t length)
{
    if (offset + (uint64_t)length > g_stick.size()) return 0;
    memcpy(dst, g_stick.data() + offset, length);
    return 1;
}
}

/* a row the test gave a site behaves as hooks.cpp: written while the site holds its jal */
uint32_t mhfu_hook_address(mhfu_hook_id_t id, uint32_t) { return g_sites[id].first; }

mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t id, const mhfu_hook_target_t *target)
{
    if (g_hook_fails) return MHFU_HOOK_CONFLICT;
    if (target->at && cave_words(target->at) < target->cap) return MHFU_HOOK_NOSPACE;
    if (!target->pre && target->post) g_effect = target->post;
    if (target->pre) g_wrap_pre = target->pre, g_wrap_post = target->post;
    if (!g_sites.count(id)) return MHFU_HOOK_OK;
    const uint32_t address = g_sites[id].first, jal = mips_jal(g_sites[id].second);
    if (mhfu_mem_read_u32(address) != jal && mhfu_mem_read_u32(address) != HOST_PATCHED)
        return MHFU_HOOK_BADARG;
    mhfu_mem_write_u32(address, HOST_PATCHED);
    return MHFU_HOOK_OK;
}

extern "C" {
uint8_t *host_ram(uint32_t address) { return to_host(address, 1); }
const char *host_log(void) { return g_log.c_str(); }
void host_hooked(uint32_t address, uint32_t original) { g_originals[address] = original; }
void host_stick(const char *bytes, uint32_t size) { g_stick.assign(bytes, size); }
void host_refuse_file(uint32_t file) { g_refused_file = file; }
void host_loaded(uint32_t file) { mhfu_own_species_loaded(file); }
uint32_t host_handle(void) { return g_handle; }
const uint32_t *host_vtable(void) { return g_vtable; }
/* the group list the test found in the table */
const char *host_list(uint32_t) { return (const char *)g_group; }
void host_land(int id, int landed) { if (landed) g_landed.insert(id); else g_landed.erase(id); }
void host_site(int id, uint32_t address, uint32_t callee) { g_sites[id] = {address, callee}; }
int host_overlay_hooks(void) { return g_overlay_hooks; }
const uint32_t *host_stand_in(void) { return g_stand_in; }
void host_fail(int hooks, int inject) { g_hook_fails = hooks; g_inject_fails = inject; }
const char *host_served(uint32_t *file) { *file = g_served_file; return g_served.c_str(); }
/* what the save adder's wrapper runs before and after it; 0 while the row is not installed */
int host_save_pre(void) { if (g_wrap_pre) g_wrap_pre(0); return g_wrap_pre != 0; }
void host_save_post(void) { if (g_wrap_post) g_wrap_post(0); }
void host_slots(int own, int family) { g_slot_own = own; g_slot_family = family; }
/* what the effect's wrapper runs behind the factory; 0 while the row is not installed */
int host_effect(uint32_t effect, uint32_t entity)
{
    mhfu_regs_t regs = {};
    regs.v0 = effect;
    regs.s1 = entity;
    if (g_effect) g_effect(&regs);
    return g_effect != 0;
}
void host_reset(void)
{
    g_effect = 0;
    g_slot_own = g_slot_family = -1;
    g_wrap_pre = g_wrap_post = 0;
    g_caves.clear();
    g_overlay_hooks = 0;
    g_stand_in[0] = g_stand_in[1] = 0;
    memset(g_arena.data(), 0, g_arena.size());
    g_log.clear();
    g_served.clear();
    g_landed.clear();
    g_sites.clear();
    g_originals.clear();
    g_stick.clear();
    g_refused_file = g_mesh = 0;
    g_tables = {0, 0, 0, 0, 0};
    g_has_tables = 0;
    g_handle = 0;
    g_attacks = 0;
    g_listed = 0;
    g_live_attacks = g_live_sets = 0;
    memset(g_vtable, 0, sizeof(g_vtable));
    memset(g_region, 0, sizeof(g_region));
    g_choose = 0;
    memset(g_build, 0, sizeof(g_build));
    memset(g_size, 0, sizeof(g_size));
    g_claimed = g_refused = g_boot_rows = g_hook_fails = g_inject_fails = 0;
}
}
