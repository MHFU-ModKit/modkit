/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* brain.cpp itself over memory, a stick and a served-file state the test owns. */
#include <string.h>
#include <string>

#include "../src/brain.cpp"

#define ARENA_BASE  0x08000000u   /* noaddr */
#define ARENA_BYTES 0x04000000u

static uint8_t g_arena[ARENA_BYTES];
static std::string g_stick;
static uint32_t g_staged, g_refused;
static void (*g_on_load)(uint32_t);

uint8_t *bytes_at(uint32_t address) { return &g_arena[(address - ARENA_BASE) % ARENA_BYTES]; }

void mhfu_log(const char *, ...) {}
int mhfu_ai_on_chunk(mhfu_chunk_fn) { return 0; }
int mhfu_inject_refused(uint32_t file_id) { return file_id == g_refused; }
void mhfu_inject_on_load(void (*listener)(uint32_t)) { g_on_load = listener; }
void mhfu_xram_init(void) { mhfu_xram_mode = XRAM_RAW; }
int mhfu_xram_mode;

uint32_t mhfu_xram_peek(const char *, void *dst, uint32_t length)
{
    memcpy(dst, g_stick.data(), length);
    return length;
}

uint32_t mhfu_xram_stage_file(const char *, uint32_t *size)
{
    memcpy(bytes_at(g_staged), g_stick.data(), g_stick.size());
    *size = (uint32_t)g_stick.size();
    return g_staged;
}

uint32_t mhfu_xram_stage_part(const char *, uint32_t, uint32_t *, uint32_t *) { return 0; }

extern "C" {

/* Installs the container, staged at `at`; the row it names, or a failure. */
int brain_wired_install(const uint8_t *file, uint32_t size, uint32_t at)
{
    g_stick.assign((const char *)file, size);
    g_staged = at;
    return mhfu_brain_install("ms0:/brain");
}

/* brain_wired_install for `row`. */
int brain_wired_install_row(const uint8_t *file, uint32_t size, uint32_t at, int row)
{
    g_stick.assign((const char *)file, size);
    g_staged = at;
    return mhfu_brain_install_row("ms0:/brain", row);
}

/* A load of `file_id` ends, refused or not. */
void brain_wired_load(uint32_t file_id, int refused)
{
    g_refused = refused ? file_id : 0;
    if (g_on_load) g_on_load(file_id);
}

uint8_t *brain_wired_at(uint32_t address) { return bytes_at(address); }

} /* extern "C" */
