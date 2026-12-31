/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* inject.cpp itself over game memory, a memory stick and hooks the test owns. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <map>
#include <string>
#include <vector>

#include "../src/core/inject.cpp"

#define ARENA_BASE  0x08000000u   /* noaddr */
#define ARENA_BYTES 0x02000000u

static std::vector<uint8_t> g_arena(ARENA_BYTES);
static std::map<std::string, std::string> g_stick;
static std::map<uint32_t, uint32_t> g_sizes;       /* the game's own file sizes */
static std::vector<std::string> g_open;
static std::vector<long long> g_seek;
static std::string g_log;
static uint32_t g_original[7], g_original_calls, g_size_inside;
static std::vector<uint32_t> g_reads;              /* address, length */
static int g_read_limit = -1;                      /* bytes a file yields, -1 all */
static int g_refuse = -1;                          /* the hook row refused */
static int g_installed, g_released;
static mhfu_quest_targets_cb_t g_targets;
static std::vector<uint32_t> g_heard;              /* file, served, refused per load */
static std::vector<uint32_t> g_own;                /* what own_species.cpp was told */
static std::vector<uint32_t> g_caches;             /* kind, address, length, reads before it */

static void heard(uint32_t file)
{
    g_heard.push_back(file);
    g_heard.push_back((uint32_t)mhfu_inject_served(file, find(file)->path));
    g_heard.push_back((uint32_t)mhfu_inject_refused(file));
}

extern "C" void mhfu_own_species_loaded(uint32_t file)
{
    g_own.push_back(file);
    g_own.push_back((uint32_t)mhfu_inject_refused(file));
}

volatile uint32_t *mhfu_host_word(uint32_t addr)
{
    return (volatile uint32_t *)&g_arena[(addr - ARENA_BASE) % ARENA_BYTES];
}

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

mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t id, const mhfu_hook_target_t * /*target*/)
{
    if (id == g_refuse) return MHFU_HOOK_NOT_ORIGINAL;
    g_installed++;
    return MHFU_HOOK_OK;
}

void mhfu_hook_release(const char * /*owner*/) { g_released++; }

mhfu_hook_rc_t mhfu_event_on(mhfu_event_id_t /*event*/, mhfu_event_fn_t callback,
                             int /*priority*/, const char * /*owner*/)
{
    g_targets = (mhfu_quest_targets_cb_t)callback;
    return MHFU_HOOK_OK;
}

int sceIoGetstat(const char *path, SceIoStat *stat)
{
    if (!g_stick.count(path)) return -1;
    stat->st_size = (long long)g_stick[path].size();
    return 0;
}

SceUID sceIoOpen(const char *path, int, int)
{
    if (!g_stick.count(path)) return -1;
    g_open.push_back(g_stick[path]);
    g_seek.push_back(0);
    return (SceUID)g_open.size() - 1;
}

long long sceIoLseek(SceUID file, long long offset, int whence)
{
    g_seek[file] = whence == PSP_SEEK_END ? (long long)g_open[file].size() + offset : offset;
    return g_seek[file];
}

int sceIoRead(SceUID file, void *data, unsigned size)
{
    long long left = (long long)g_open[file].size() - g_seek[file];
    if (g_read_limit >= 0 && g_read_limit - g_seek[file] < left) left = g_read_limit - g_seek[file];
    if (left < 0) left = 0;
    const unsigned bytes = size < (unsigned long long)left ? size : (unsigned)left;
    memcpy(data, g_open[file].data() + g_seek[file], bytes);
    g_reads.push_back(ARENA_BASE + (uint32_t)((uint8_t *)data - g_arena.data()));
    g_reads.push_back(size);
    g_seek[file] += bytes;
    return (int)bytes;
}

int sceIoClose(SceUID) { return 0; }
static void cache(uint32_t kind, const void *start, unsigned size)
{
    g_caches.push_back(kind);
    g_caches.push_back(ARENA_BASE + (uint32_t)((const uint8_t *)start - g_arena.data()));
    g_caches.push_back(size);
    g_caches.push_back((uint32_t)g_reads.size() / 2);
}

void sceKernelDcacheWritebackRange(const void *start, unsigned size) { cache(1, start, size); }
void sceKernelDcacheWritebackInvalidateRange(const void *start, unsigned size) { cache(2, start, size); }

uint32_t mhfu_host_file_size(uint32_t, uint32_t file)
{
    return g_sizes.count(file) ? g_sizes[file] : 0;
}

uint32_t mhfu_host_load_async(uint32_t self, uint32_t file, uint32_t buffer, uint32_t size,
                              uint32_t notify, uint32_t cancelled, uint32_t flag)
{
    const uint32_t arguments[7] = {self, file, buffer, size, notify, cancelled, flag};
    memcpy(g_original, arguments, sizeof(arguments));
    g_original_calls++;
    g_size_inside = file_size(self, file);       /* what a queued -1 size reads */
    return 0x600D;
}

extern "C" {

void host_reset(void)
{
    g_arena.assign(ARENA_BYTES, 0);
    g_stick.clear(); g_sizes.clear(); g_open.clear(); g_seek.clear(); g_reads.clear();
    g_log.clear(); g_heard.clear(); g_own.clear(); g_caches.clear();
    mhfu_inject_on_load(heard);
    g_original_calls = 0; g_read_limit = -1; g_refuse = -1; g_installed = g_released = 0;
    memset(g_entries, 0, sizeof(g_entries));
    g_plan = g_base = g_fallback = 0;
    g_hooked = g_foreign = 0;
}

void host_poke(uint32_t addr, uint32_t value) { *mhfu_host_word(addr) = value; }
uint32_t host_peek(uint32_t addr) { return *mhfu_host_word(addr); }
void host_read(uint32_t addr, uint8_t *out, uint32_t length)
{
    memcpy(out, bytes_at(addr), length);
}
void host_fill(uint32_t addr, int byte, uint32_t length) { memset(bytes_at(addr), byte, length); }
void host_file(const char *path, const char *data, int length)
{
    if (length < 0) g_stick.erase(path);
    else g_stick[path] = std::string(data, (size_t)length);
}
void host_size(uint32_t file, uint32_t size) { g_sizes[file] = size; }
void host_read_limit(int bytes) { g_read_limit = bytes; }
void host_refuse(int row) { g_refuse = row; }
int host_installed(void) { return g_installed; }
int host_released(void) { return g_released; }
void host_new_plan(void) { g_targets(0); }
uint32_t host_file_size(uint32_t file) { return file_size(1, file); }
uint32_t host_load(uint32_t file, uint32_t buffer, uint32_t size, uint32_t notify,
                   uint32_t cancelled, uint32_t flag)
{
    g_reads.clear(); g_caches.clear();
    return load_async(1, file, buffer, size, notify, cancelled, flag);
}
int host_original(uint32_t *arguments)
{
    memcpy(arguments, g_original, sizeof(g_original));
    return (int)g_original_calls;
}
uint32_t host_size_inside(void) { return g_size_inside; }
int host_reads(uint32_t *out, int cap)
{
    for (int index = 0; index < (int)g_reads.size() && index < cap; index++)
        out[index] = g_reads[index];
    return (int)g_reads.size();
}
int host_caches(uint32_t *out, int cap)
{
    for (int index = 0; index < (int)g_caches.size() && index < cap; index++) out[index] = g_caches[index];
    return (int)g_caches.size();
}
const char *host_log(void) { return g_log.c_str(); }
int host_own_heard(uint32_t *out, int cap)
{
    for (int index = 0; index < (int)g_own.size() && index < cap; index++) out[index] = g_own[index];
    return (int)g_own.size();
}
int host_heard(uint32_t *out, int cap)
{
    for (int index = 0; index < (int)g_heard.size() && index < cap; index++) out[index] = g_heard[index];
    return (int)g_heard.size();
}

uint32_t host_base(void) { return inject_plan_base(word_at); }
int host_open(void) { return inject_plan_open(word_at); }
void host_need(uint32_t quest, uint32_t candidate, uint32_t bytes, uint32_t *out)
{
    const inject_need_t need =
        inject_plan_need(word_at, planned_bytes, (void *)1, quest, candidate, bytes);
    out[0] = need.groups; out[1] = need.area; out[2] = (uint32_t)need.counted;
}

} /* extern "C" */
