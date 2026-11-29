/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Static mod table: MHFU_MOD descriptors from the mhfu_mods section, initialised in dependency
 * order and shut down in reverse, each mod's events and patches dropped with it. */
#include <string.h>

#include "mhfu/mod.h"
#include "mhfu/events.h"
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "internal.h"

extern "C" {
extern const mhfu_mod_t __start_mhfu_mods[];
extern const mhfu_mod_t __stop_mhfu_mods[];
}

#define MAX_MODS 32

enum mod_state { MS_PENDING = 0, MS_ACTIVE, MS_REFUSED };

static const mhfu_mod_t *g_mods[MAX_MODS];
static uint8_t           g_state[MAX_MODS];
static int               g_mod_count = 0;
static const mhfu_mod_t *g_init_order[MAX_MODS];
static int               g_init_count = 0;

/* True if `id` appears as a whitespace-separated token in `list`. */
static int list_has(const char *list, const char *id)
{
    if (!list || !id) return 0;
    size_t idlen = strlen(id);
    const char *cursor = list;
    while (*cursor) {
        while (*cursor == ' ' || *cursor == '\t') cursor++;
        const char *start = cursor;
        while (*cursor && *cursor != ' ' && *cursor != '\t') cursor++;
        size_t toklen = (size_t)(cursor - start);
        if (toklen == idlen && strncmp(start, id, idlen) == 0) return 1;
    }
    return 0;
}

static int find_mod(const char *id)
{
    for (int index = 0; index < g_mod_count; index++)
        if (g_mods[index]->id && strcmp(g_mods[index]->id, id) == 0) return index;
    return -1;
}

/* Does any already-active mod declare `id` as a conflict, or does `id`
 * conflict an active mod? (symmetric check) */
static int conflicts_active(const mhfu_mod_t *mod)
{
    for (int index = 0; index < g_mod_count; index++) {
        if (g_state[index] != MS_ACTIVE) continue;
        const mhfu_mod_t *other = g_mods[index];
        if (list_has(mod->conflicts, other->id)) return 1;
        if (list_has(other->conflicts, mod->id)) return 1;
    }
    return 0;
}

/* All `needs` satisfied (each named mod is active)? Returns 0 if a needed
 * mod is REFUSED/absent (unsatisfiable), 1 if all active, -1 if still
 * pending (a needed mod hasn't been tried yet). */
static int needs_ready(const mhfu_mod_t *mod)
{
    if (!mod->needs || !*mod->needs) return 1;
    const char *cursor = mod->needs;
    int all = 1;
    while (*cursor) {
        while (*cursor == ' ' || *cursor == '\t') cursor++;
        const char *start = cursor;
        while (*cursor && *cursor != ' ' && *cursor != '\t') cursor++;
        size_t len = (size_t)(cursor - start);
        if (len == 0) break;
        char id[64];
        if (len >= sizeof(id)) len = sizeof(id) - 1;
        memcpy(id, start, len); id[len] = 0;
        int mod_index = find_mod(id);
        if (mod_index < 0 || g_state[mod_index] == MS_REFUSED) return 0;  /* unsatisfiable */
        if (g_state[mod_index] != MS_ACTIVE) all = -1;              /* not yet */
    }
    return all;
}

static void release(const char *id)
{
    mhfu_event_release(id);
    mhfu_hook_release(id);
}

extern "C" void mhfu_mod_init_all(void)
{
    g_mod_count = 0;
    for (const mhfu_mod_t *mod = __start_mhfu_mods;
         mod < __stop_mhfu_mods && g_mod_count < MAX_MODS; mod++) {
        if (!mod->id) continue;
        g_mods[g_mod_count] = mod;
        g_state[g_mod_count] = MS_PENDING;
        g_mod_count++;
    }
    mhfu_log("[mods] %d descriptor(s) found", g_mod_count);

    int progress = 1;
    while (progress) {
        progress = 0;
        for (int index = 0; index < g_mod_count; index++) {
            if (g_state[index] != MS_PENDING) continue;
            const mhfu_mod_t *mod = g_mods[index];
            if (conflicts_active(mod)) {
                g_state[index] = MS_REFUSED;
                mhfu_log("[mods] '%s' REFUSED (conflict)", mod->id);
                progress = 1;
                continue;
            }
            int needs_state = needs_ready(mod);
            if (needs_state == 0) {
                g_state[index] = MS_REFUSED;
                mhfu_log("[mods] '%s' REFUSED (unmet dependency)", mod->id);
                progress = 1;
                continue;
            }
            if (needs_state < 0) continue;   /* deps pending — retry next pass */
            int status = mod->init ? mod->init() : 0;
            if (status == 0) {
                g_state[index] = MS_ACTIVE;
                g_init_order[g_init_count++] = mod;
                mhfu_log("[mods] '%s' v%s active", mod->id,
                         mod->version ? mod->version : "?");
            } else {
                g_state[index] = MS_REFUSED;
                release(mod->id);   /* what it registered before failing */
                mhfu_log("[mods] '%s' init failed rc=%d", mod->id, status);
            }
            progress = 1;
        }
    }
    for (int index = 0; index < g_mod_count; index++)
        if (g_state[index] == MS_PENDING)
            mhfu_log("[mods] '%s' SKIPPED (dependency cycle / never ready)",
                     g_mods[index]->id);
}

extern "C" void mhfu_mod_shutdown_all(void)
{
    for (int index = g_init_count - 1; index >= 0; index--) {
        const mhfu_mod_t *mod = g_init_order[index];
        if (mod->shutdown) mod->shutdown();
        release(mod->id);
    }
    g_init_count = 0;
}
