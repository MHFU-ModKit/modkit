/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* quest.cpp itself over game memory the test owns. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <string>
#include <vector>

#include "../src/core/quest.cpp"

#define ARENA_BASE  0x08000000u   /* noaddr */
#define ARENA_BYTES 0x02000000u

static std::vector<uint8_t> g_arena(ARENA_BYTES);
static std::string g_log;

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

void mhfu_mem_write_f32(uint32_t address, float value)
{
    uint8_t *cell = to_host(address, 4);
    if (cell) memcpy(cell, &value, 4);
}

int mhfu_mem_valid(uint32_t address) { return to_host(address, 4) != 0; }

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

static uint32_t (*g_overlay)(uint32_t species);
static int g_own_number, g_own_family, g_own_ready;
static int g_listed = -1;

void mhfu_own_species_note_quest(int listed) { g_listed = listed; }

int mhfu_own_species_ready(void) { return g_own_ready; }

int mhfu_own_species_family(int number)
{
    return g_own_number && number == g_own_number ? g_own_family : number;
}

/* the one engine function quest.cpp calls: the test answers for it */
extern "C" uint32_t mhfu_call(uint32_t address, uint32_t a0, uint32_t, uint32_t, uint32_t, uint32_t,
                              uint32_t, uint32_t)
{
    return address == MHFU_SPECIES_OVERLAY_FILE ? g_overlay(a0) : 0;
}

static int (*g_handler)(void);
void mhfu_event_fire(mhfu_event_id_t, const void *) { if (g_handler) g_handler(); }
mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t, const mhfu_hook_target_t *) { return MHFU_HOOK_OK; }

extern "C" {
void host_overlays(uint32_t (*overlay)(uint32_t)) { g_overlay = overlay; }
uint8_t *host_ram(uint32_t address) { return to_host(address, 1); }
void host_own(int number, int family, int ready)
{
    g_own_number = number;
    g_own_family = family;
    g_own_ready = ready;
}
void host_handler(int (*handler)(void)) { g_handler = handler; }
int host_targets(uint32_t quest)
{
    mhfu_regs_t regs = {};
    regs.a0 = quest;
    targets_pre(&regs);
    return g_listed;
}
const char *host_log(void) { return g_log.c_str(); }
void host_reset(void)
{
    memset(g_arena.data(), 0, g_arena.size());
    g_log.clear();
    g_own_number = g_own_ready = 0;
    g_listed = -1;
    g_handler = 0;
}
}
