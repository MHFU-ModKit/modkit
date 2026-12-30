/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* own_species.cpp itself over game memory the test owns. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <string>
#include <vector>

#include "../src/core/own_species.cpp"

#define ARENA_BASE  0x08800000u   /* noaddr */
#define ARENA_BYTES 0x01800000u

static std::vector<uint8_t> g_arena(ARENA_BYTES);
static std::string g_log;
static uint32_t g_cave[64];
static uint8_t g_landed[2], g_hook_fails, g_inject_fails;
static std::string g_served;
static uint32_t g_served_file;
static std::vector<int> g_installed;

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

extern "C" {
void mhfu_smc_patch_word(uint32_t address, uint32_t word) { mhfu_mem_write_u32(address, word); }
uint32_t *mhfu_cave_alloc(int) { return g_cave; }
void mhfu_hook_flush_caches(void) {}
int mhfu_ai_install_overlay_loaded(void) { return 0; }
int mhfu_inject_register(uint32_t file, const char *path)
{
    if (g_inject_fails) return -1;
    g_served_file = file;
    g_served = path;
    return 0;
}
/* landed by the order the rows were installed in: the jal, then the tail jump */
int mhfu_hook_pristine(mhfu_hook_id_t id, uint32_t)
{
    for (size_t place = 0; place < g_installed.size() && place < 2; place++)
        if (g_installed[place] == id) return !g_landed[place];
    return 1;
}
}

mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t id, const mhfu_hook_target_t *)
{
    if (!g_hook_fails) g_installed.push_back(id);
    return g_hook_fails ? MHFU_HOOK_CONFLICT : MHFU_HOOK_OK;
}

extern "C" {
uint8_t *host_ram(uint32_t address) { return to_host(address, 1); }
const char *host_log(void) { return g_log.c_str(); }
/* the group list the test found in the table */
const char *host_list(uint32_t) { return (const char *)g_group; }
void host_land(int call, int jump) { g_landed[0] = (uint8_t)call; g_landed[1] = (uint8_t)jump; }
void host_fail(int hooks, int inject) { g_hook_fails = hooks; g_inject_fails = inject; }
const char *host_served(uint32_t *file) { *file = g_served_file; return g_served.c_str(); }
void host_reset(void)
{
    memset(g_arena.data(), 0, g_arena.size());
    g_log.clear();
    g_served.clear();
    g_installed.clear();
    memset(g_region, 0, sizeof(g_region));
    g_claimed = g_refused = g_boot_rows = g_hook_fails = g_inject_fails = 0;
    g_landed[0] = g_landed[1] = 1;
}
}
